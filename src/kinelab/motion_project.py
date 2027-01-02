"""A registered motion project shares one film selection across Studio and chat."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from .film_session import FilmSession, require
from .films.review import Film
from .preview import _fingerprint
from .projects import resolve_project


@dataclass(frozen=True)
class TrackReport:
    samples: int
    players: int
    reasons: tuple[str, ...]
    provisional_codes: tuple[str, ...]
    metrics: dict


@dataclass(frozen=True)
class TrainingRecipe:
    model: str
    steps: int
    scope: str


class MotionProject:
    def __init__(
        self,
        registry: Path,
        name: str,
        session: FilmSession,
        catalog: Callable[[], dict[str, str]],
        tracking: Callable[[Film], TrackReport],
        recipe: Callable[[Film], TrainingRecipe | None],
        launch: Callable[[str, str], None],
        status: Callable[[str], dict],
    ):
        self.registry = registry
        self.name = name
        self.session = session
        self.catalog = catalog
        self.tracking = tracking
        self.recipe = recipe
        self.launch = launch
        self.status = status
        self.selection = self._selection()
        self.revoked = False
        self.previews = {}
        self.started = set()
        self.catalog_ref = _fingerprint(self._entries())
        with closing(sqlite3.connect(session.db)) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS motion_labels(
                project TEXT, ref TEXT, catalog TEXT, frame INTEGER, code TEXT,
                saved_at TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(project,ref,catalog,frame,code))""")

        session.reader.bind_access(self._authorize)

    def _authorize(self):
        require(not self.revoked)
        try:
            require(self._selection() == self.selection)
        except (ValueError, PermissionError):
            self.revoked = True
            raise

    def _selection(self):
        selected = resolve_project(
            self.registry, {"project": self.name, "capability": "motion"}
        )
        require(selected.root == self.session.db.parent.resolve())
        require(selected.project == self.session.project)
        require(
            selected.operator == self.session.operator and selected.plays == self.session.plays
        )
        require(selected.feedback_allowed == self.session.feedback)
        return selected

    def _entries(self):
        self._authorize()
        require(any(self.session.reader.load(key) for key in self.session.plays))
        entries = self.catalog()
        require(isinstance(entries, dict))
        require(entries and all(k.strip() and v.strip() for k, v in entries.items()))
        return entries.copy()

    def _catalog(self):
        entries = self._entries()
        require(_fingerprint(entries) == self.catalog_ref)
        return entries

    def _film(self, play_id):
        self._authorize()
        film = self.session.film(play_id)
        require(film.events.window.project == self.name)
        return film

    def open_project(self, project):
        require(project == self.name)
        entries = self._catalog()
        plays = []
        for key in self.session.plays:
            try:
                film = self._film(key)
            except (OSError, ValueError):
                continue
            plays.append(
                {"play_id": key, "title": film.title, "comparison": film.prediction is not None}
            )
        require(plays)
        return {
            "status": "ready",
            "project": project,
            "movements": len(entries),
            "plays": plays,
        }

    def search_movements(self, query):
        term = query.strip().casefold()
        require(term)
        matches = [
            {"code": k, "movement": v}
            for k, v in self._catalog().items()
            if term in f"{k} {v}".casefold()
        ]
        matches.sort(key=lambda x: x["code"].casefold() != term)
        return {"status": "ready", "matches": matches[:20], "total": len(matches)}

    def _report(self, film):
        report = self.tracking(film)
        require(report.samples > 0 and report.players > 0)
        require(set(report.provisional_codes) <= self._catalog().keys())
        return {"play_id": film.play_id, "review_ref": film.review_ref, **asdict(report)}

    def track_play(self, play_id):
        report = self._report(self._film(play_id))
        return {
            "status": "ready",
            "source": "saved_tracks",
            "eligible": not report["reasons"],
            **report,
        }

    def label_moment(self, pause_id, code):
        require(self.session.feedback)
        with self.session.paused_write(pause_id) as (conn, moment, film):
            require(film.events.window.project == self.name)
            catalog = self._catalog()
            require(code in catalog)
            conn.execute(
                """INSERT INTO motion_labels(project,ref,catalog,frame,code)
                VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (self.name, film.review_ref, _fingerprint(catalog), moment["frame"], code),
            )
            return {
                "status": "ready",
                "play_id": film.play_id,
                "frame": moment["frame"],
                "code": code,
            }

    def list_labels(self, play_id):
        require(self.session.feedback)
        report = self._report(self._film(play_id))
        catalog = self._catalog()
        with closing(sqlite3.connect(self.session.db)) as conn:
            rows = conn.execute(
                """SELECT frame,code FROM motion_labels WHERE
                project=? AND ref=? AND catalog=? ORDER BY frame,code""",
                (self.name, report["review_ref"], _fingerprint(catalog)),
            ).fetchall()
        return {
            "status": "ready",
            "play_id": play_id,
            "review_ref": report["review_ref"],
            "provisional_codes": report["provisional_codes"],
            "labels": [
                {"frame": frame, "code": code, "movement": catalog[code]}
                for frame, code in rows
            ],
        }

    def plan_for(self, play_id):
        film = self._film(play_id)
        report = self._report(film)
        if report["reasons"]:
            return {"status": "blocked", **report}
        recipe = self.recipe(film)
        if recipe is None:
            return {"status": "blocked", **report, "reasons": ["No approved recipe."]}
        require(recipe.steps > 0 and recipe.scope and recipe.model)
        plan = {
            "project": self.name,
            "policy": self.selection.policy_version,
            "catalog_ref": self.catalog_ref,
            **report,
            **asdict(recipe),
        }
        ref = _fingerprint([self.session.operator, plan])
        return {"status": "ready", **plan, "request_ref": ref}

    def preview_training(self, play_id):
        plan = self.plan_for(play_id)
        if plan["status"] == "ready":
            self.previews[plan["request_ref"]] = play_id
        return plan

    def _current(self, ref):
        require(ref in self.previews)
        plan = self.plan_for(self.previews[ref])
        require(plan.get("request_ref") == ref)
        return plan

    async def start_training(self, elicit, request_ref):
        plan = self._current(request_ref)
        if request_ref in self.started or self.status(request_ref)["state"] != "not_started":
            return self.training_status(request_ref)
        try:
            answer = await elicit(
                message=f"Train {plan['model']} on {self.name} / {plan['play_id']} for {plan['steps']} steps? {plan['scope']} Request {request_ref}",
                requested_schema={
                    "type": "object",
                    "properties": {
                        "confirm": {"type": "boolean", "title": "Start this local training run"}
                    },
                    "required": ["confirm"],
                },
            )
        except Exception:  # noqa: BLE001
            return {
                "status": "blocked",
                "next": "Training needs a client with interactive confirmation.",
            }
        if (
            answer.action != "accept"
            or not answer.content
            or answer.content.get("confirm") is not True
        ):
            return {"status": "blocked", "next": "No run requested. Preview again to retry."}
        current = self._current(request_ref)
        if (
            request_ref not in self.started
            and self.status(request_ref)["state"] == "not_started"
        ):
            self.started.add(request_ref)
            try:
                self.launch(current["play_id"], request_ref)
            except Exception:
                # A lost acknowledgement can still mean the host queued the run.
                if self.status(request_ref)["state"] == "not_started":
                    self.previews.pop(request_ref, None)
                    self.started.remove(request_ref)
                raise
        return self.training_status(request_ref)

    def training_status(self, request_ref):
        if request_ref not in self.previews:
            for key in self.session.plays:
                try:
                    plan = self.plan_for(key)
                except (ValueError, OSError):
                    continue
                if plan.get("request_ref") == request_ref:
                    break
            else:
                raise ValueError("unknown_run")
        else:
            plan = self._current(request_ref)
        return {
            "status": "ready",
            "play_id": plan["play_id"],
            "request_ref": request_ref,
            **self.status(request_ref),
        }

    def register_tools(self, add):
        play = {"play_id": {"type": "string", "enum": list(self.session.plays)}}
        ref = {"request_ref": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}
        string = {"type": "string"}
        add(
            "open_project",
            self.open_project,
            "List this project's available plays and catalog size.",
            {"project": {"type": "string", "enum": [self.name]}},
            ["project"],
        )
        add(
            "search_movements",
            self.search_movements,
            "Find movement codes by name, family or code.",
            {"query": string},
            ["query"],
        )
        add(
            "track_play",
            self.track_play,
            "Validate saved tracks and report training exclusions. No new extraction.",
            play,
            ["play_id"],
        )
        if self.session.feedback:
            add(
                "label_moment",
                self.label_moment,
                "Save a reviewer-selected movement at the current pause. Labels cannot approve training.",
                {"pause_id": string, "code": string},
                ["pause_id", "code"],
                writes=True,
            )
            add(
                "list_labels",
                self.list_labels,
                "List saved frame labels separately from provisional play tags.",
                play,
                ["play_id"],
            )
        add(
            "preview_training",
            self.preview_training,
            "Check eligibility and preview a fixed training recipe without launching.",
            play,
            ["play_id"],
        )
        add(
            "start_training",
            self.start_training,
            "Request human confirmation for the exact preview, then queue once.",
            ref,
            ["request_ref"],
            writes=True,
        )
        add(
            "training_status",
            self.training_status,
            "Read a training run by its preview reference.",
            ref,
            ["request_ref"],
        )
