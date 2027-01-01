"""Disposable, single-browser demonstration. Anyone on this machine can participate."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from blind_trials import RATERS, RUNS, protocol
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from reach import stimulus as make_pair
from starlette.exceptions import HTTPException as StaticError

from kinelab.assignments import assign_trials
from kinelab.ratings import rating_app
from kinelab.receipt import _reject_duplicate_fields


def demo(root, static):
    if not (static / "index.html").is_file():
        raise SystemExit("No trial started. Run npm --prefix studio run build and retry.")
    plan = protocol()
    assigned = assign_trials(root, plan, approved_sha256=plan.protocol_sha256, receipt_ids=RUNS)
    app = rating_app(root / "practice.sqlite", assigned)
    rater = RATERS[0]
    bearer = ("Bearer " + app.state.sessions[rater]).encode()
    pairs = {"practice": (0, "left")}
    for answer in assigned.answers_for(rater):
        pairs[answer.token] = (plan.examples.index(answer.example) + 1, answer.candidate_side)

    @app.post("/stimulus")
    async def stimulus(request: Request):
        try:
            data = json.loads(await request.body(), object_pairs_hook=_reject_duplicate_fields)
        except (ValueError, RecursionError):
            raise HTTPException(422) from None
        if (
            not isinstance(data, dict)
            or set(data) != {"token"}
            or not isinstance(data["token"], str)
        ):
            raise HTTPException(422)
        if data["token"] not in pairs:
            raise HTTPException(403)
        return make_pair(*pairs[data["token"]])

    local_only(app, static, 8000, bearer)
    return app


def local_only(app, static, port, bearer=None):
    files = StaticFiles(directory=static, html=True)

    @app.middleware("http")
    async def local_browser(request: Request, call_next):
        host = f"127.0.0.1:{port}"
        if (
            not request.client
            or request.client.host != "127.0.0.1"
            or request.headers.getlist("host") != [host]
            or "authorization" in request.headers
        ):
            return JSONResponse({}, status_code=403)
        if request.method == "GET":
            try:
                response = await files.get_response(
                    files.get_path(request.scope), request.scope
                )
            except StaticError as error:
                return JSONResponse({}, status_code=error.status_code)
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
            )
            return response
        if request.method != "POST" or request.headers.getlist("origin") != [f"http://{host}"]:
            return JSONResponse({}, status_code=403)
        if bearer:
            request.scope["headers"].append((b"authorization", bearer))
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        site = Path(__file__).resolve().parents[1] / "studio" / "dist"
        uvicorn.run(demo(Path(folder), site), host="127.0.0.1", port=8000, proxy_headers=False)
