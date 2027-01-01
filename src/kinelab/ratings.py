"""Local blind preference collection. Keep the database and session map private."""

import json
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .assignments import Assignments
from .receipt import _reject_duplicate_fields


class _Rating(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    token: str
    choice: Literal["left", "right"]


def _check_assignment(db: sqlite3.Connection, study: str, identity: str) -> None:
    row = db.execute("SELECT identity FROM rating_studies WHERE study = ?", (study,)).fetchone()
    if row != (identity,):
        raise ValueError("assignment_mismatch")


def _has_withdrawals(db):
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='panel_withdrawals'"
        ).fetchone()
        is not None
    )


def _withdrawn(db, study, slot=None):
    return (
        _has_withdrawals(db)
        and db.execute(
            "SELECT 1 FROM panel_withdrawals WHERE (controls=? OR scored=?) AND (? IS NULL OR slot=?)",
            (study, study, slot, slot),
        ).fetchone()
        is not None
    )


def _initialize(path: Path, study: str, identity: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS rating_studies (
            study TEXT PRIMARY KEY NOT NULL, identity TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS ratings (
            study TEXT NOT NULL, rater TEXT NOT NULL, trial TEXT NOT NULL,
            choice TEXT NOT NULL CHECK (choice IN ('left', 'right')),
            PRIMARY KEY (study, rater, trial)
        )""")
        db.execute(
            "INSERT INTO rating_studies VALUES (?, ?) ON CONFLICT(study) DO NOTHING",
            (study, identity),
        )
        _check_assignment(db, study, identity)


def _progress(
    path: Path,
    study: str,
    identity: str,
    rater: str,
    trials: tuple[dict[str, str], ...],
    rating: _Rating | None,
    check_session: Callable[[], None],
    slot: int,
) -> dict:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE" if rating else "BEGIN")
        check_session()
        _check_assignment(db, study, identity)
        if _withdrawn(db, study, slot):
            raise HTTPException(403, "access_denied")
        saved = dict(
            db.execute(
                "SELECT trial, choice FROM ratings WHERE study = ? AND rater = ?",
                (study, rater),
            )
        )
        count = len(saved)
        if set(saved) != {trial["token"] for trial in trials[:count]}:
            raise ValueError("invalid_progress")
        result = {"status": "ready"}
        if rating:
            previous = saved.get(rating.token)
            if previous is not None and previous != rating.choice:
                raise HTTPException(409, "choice_conflict")
            if previous is None:
                if count == len(trials) or trials[count]["token"] != rating.token:
                    raise HTTPException(409, "resume_required")
                db.execute(
                    "INSERT INTO ratings VALUES (?, ?, ?, ?)",
                    (study, rater, rating.token, rating.choice),
                )
                count += 1
            result = {"status": "saved", **rating.model_dump()}
    return result | {
        "saved_count": count,
        "next": trials[count] if count < len(trials) else None,
    }


def rating_app(database: Path, assignments: Assignments, *, port: int = 8000) -> FastAPI:
    """Serve on 127.0.0.1 without proxy headers. Give each rater only their own session."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid_port")
    host = "127.0.0.1" if port == 80 else f"127.0.0.1:{port}"
    protocol = assignments.protocol
    sequences = {r: assignments.trials_for(r) for r in protocol.raters}
    identity = sha256(
        json.dumps([protocol.protocol_sha256, sequences], sort_keys=True).encode()
    ).hexdigest()
    _initialize(database, protocol.study_id, identity)
    app = FastAPI(openapi_url=None, redirect_slashes=False)
    app.state.sessions = {r: secrets.token_urlsafe(32) for r in sequences}

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        headers = request.headers
        auth = headers.getlist("authorization")
        if (
            request.client is None
            or request.client.host != "127.0.0.1"
            or headers.getlist("host") != [host]
            or headers.getlist("origin") != [f"http://{host}"]
            or len(auth) != 1
            or not auth[0].isascii()
        ):
            return JSONResponse({"detail": "access_denied"}, status_code=403)
        for rater, session in app.state.sessions.copy().items():
            if secrets.compare_digest(auth[0], f"Bearer {session}"):
                request.state.rater = rater
                request.state.session = session
                response = await call_next(request)
                response.headers["Cache-Control"] = "no-store"
                return response
        return JSONResponse({"detail": "access_denied"}, status_code=403)

    def progress(request: Request, rating: _Rating | None = None):
        rater = request.state.rater

        def check_session():
            current = app.state.sessions.get(rater)
            if not current or not secrets.compare_digest(current, request.state.session):
                raise HTTPException(403, "access_denied")

        check_session()
        trials = sequences[rater]
        if rating and not any(t["token"] == rating.token for t in trials):
            raise HTTPException(403, "access_denied")
        try:
            return _progress(
                database,
                protocol.study_id,
                identity,
                rater,
                trials,
                rating,
                check_session,
                protocol.raters.index(rater),
            )
        except (sqlite3.Error, ValueError):
            raise HTTPException(503, "resume_required") from None

    @app.post("/resume")
    def resume(request: Request):
        return progress(request)

    @app.post("/ratings")
    async def submit(request: Request):
        try:
            data = json.loads(await request.body(), object_pairs_hook=_reject_duplicate_fields)
            rating = _Rating.model_validate(data)
        except (ValueError, RecursionError):
            raise HTTPException(422, "invalid_rating") from None
        return await run_in_threadpool(progress, request, rating)

    return app
