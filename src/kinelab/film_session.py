"""A host-owned local viewer and a shared, revision-bound observation journal."""

import json
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_hex
from threading import Lock, Thread

from pydantic import TypeAdapter

from .film_studio import FilmStudio
from .film_view import film_page, verify_movie
from .films.review import FilmReview
from .workspace import Key


def require(condition):
    if not condition:
        raise ValueError("review_unavailable")


class FilmSession:
    def __init__(
        self,
        resolve: Callable,
        plays: tuple[str, ...],
        db: Path,
        movie: Callable,
        *,
        project: str,
        operator: str,
        feedback: bool = False,
        share_pause: bool = True,
        studio: FilmStudio | None = None,
    ):
        key = TypeAdapter(Key)
        self.project = key.validate_python(project)
        self.operator = key.validate_python(operator)
        require(type(feedback) is bool)
        self.feedback = feedback
        self.share_pause = share_pause
        require(plays and len(set(plays)) == len(plays))
        for play in plays:
            key.validate_python(play)
        self.studio = studio
        self.reader = FilmReview(
            lambda key: resolve(key) if key in plays else None, project=project
        )
        self.plays = tuple(plays)
        scope = sha256(f"{project}/{operator}".encode()).hexdigest()
        self._legacy_path = db
        self.db = db.with_name(f"{db.name}.{scope}")
        self.movie = movie
        self.lock = Lock()
        self.server = None
        self.owner = token_hex(16)
        self.prefix = "/" + token_hex(24) + "/"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS live (
                    id INTEGER PRIMARY KEY CHECK(id=1), viewer TEXT, seq INTEGER,
                    play TEXT, ref TEXT, frame INTEGER, pause TEXT, seen REAL);
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY, play TEXT, ref TEXT, frame INTEGER,
                    pause TEXT, observation TEXT, saved_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(pause, observation));
            """)

    def import_legacy_journal(self, source: Path, project, *, operator: str) -> dict:
        """The trusted host must attest ownership of the original unscoped journal."""
        require(project.session is self and self.feedback and operator == self.operator)
        require(source == self._legacy_path and source.is_file() and not source.is_symlink())
        require(not source.samefile(self.db))
        catalog = project._catalog()
        current = (self.reader.load(key) for key in self.plays)
        films = {film.review_ref: film for film in current if film is not None}
        require(films)
        try:
            with (
                closing(
                    sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
                ) as old,
                closing(sqlite3.connect(self.db)) as dest,
                dest,
            ):
                old.execute("BEGIN")
                dest.execute("BEGIN IMMEDIATE")
                for play, ref, frame, pause, text, saved in old.execute(
                    "SELECT play,ref,frame,pause,observation,saved_at FROM observations ORDER BY id"
                ):
                    require(isinstance(ref, str) and re.fullmatch("[a-f0-9]{64}", ref))
                    if ref not in films:
                        continue
                    require(play == films[ref].play_id)
                    require(type(frame) is int and 0 <= frame < films[ref].frames)
                    require(isinstance(text, str) and text.strip() and len(text) <= 2000)
                    require(isinstance(pause, str) and re.fullmatch("[a-f0-9]{32}", pause))
                    require(isinstance(saved, str) and saved.strip())
                    dest.execute(
                        """INSERT INTO observations(play,ref,frame,pause,observation,saved_at)
                        VALUES(?,?,?,?,?,?) ON CONFLICT(pause,observation) DO NOTHING""",
                        (play, ref, frame, pause, text, saved),
                    )
                    require(
                        dest.execute(
                            "SELECT play,ref,frame FROM observations WHERE pause=? AND observation=?",
                            (pause, text),
                        ).fetchone()
                        == (play, ref, frame)
                    )
                notes = dest.total_changes
                if old.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='motion_labels'"
                ).fetchone():
                    for ref, version, frame, code, saved in old.execute(
                        "SELECT ref,catalog,frame,code,saved_at FROM motion_labels WHERE project=?",
                        (self.project,),
                    ):
                        require(
                            all(
                                isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v)
                                for v in (ref, version)
                            )
                        )
                        if ref not in films or version != project.catalog_ref:
                            continue
                        require(type(frame) is int and 0 <= frame < films[ref].frames)
                        require(code in catalog and isinstance(saved, str) and saved.strip())
                        dest.execute(
                            """INSERT INTO motion_labels(project,ref,catalog,frame,code,saved_at)
                            VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                            (self.project, ref, version, frame, code, saved),
                        )
                require(project._catalog() == catalog)
                require(
                    all(
                        project._film(film.play_id).review_ref == ref
                        for ref, film in films.items()
                    )
                )
                return {"notes": notes, "labels": dest.total_changes - notes}
        except sqlite3.Error:
            raise ValueError("journal_unavailable") from None

    def film(self, key):
        require(key in self.plays)
        film = self.reader.load(key)
        require(film is not None)
        return film

    def receive(self, film, viewer, sequence, frame):
        require(re.fullmatch("[0-9a-f]{32}", viewer))
        self.update(film, viewer, sequence, frame)

    def update(self, film, viewer, sequence, frame):
        require(self.film(film.play_id).review_ref == film.review_ref)
        viewer = self.owner + viewer
        require(type(sequence) is int and 1 <= sequence <= 2**53)
        require(frame is None or (type(frame) is int and 0 <= frame < film.frames))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute("SELECT viewer,seq,ref,frame,pause FROM live").fetchone()
            same = prior and prior[0] == viewer
            if same:
                require(prior[1] < sequence and prior[2] == film.review_ref)
            else:
                require(sequence == 1)
            pause = prior[4] if same and prior[3] == frame else token_hex(16)
            conn.execute(
                "INSERT OR REPLACE INTO live VALUES(1,?,?,?,?,?,?,?)",
                (viewer, sequence, film.play_id, film.review_ref, frame, pause, time.time()),
            )

    def _moment(self, conn):
        row = conn.execute("SELECT play,ref,frame,pause,seen,viewer FROM live").fetchone()
        require(row and row[2] is not None and 0 <= time.time() - row[4] <= 90)
        play, ref, frame, pause, _, viewer = row
        require(self.share_pause or viewer.startswith(self.owner))
        film = self.film(play)
        require(film.review_ref == ref and type(frame) is int and 0 <= frame < film.frames)
        citation = self.reader.citation(film, frame)
        return {**citation, "pause_id": pause}, film

    def pause(self, play_id, review_ref, frame):
        film = self.film(play_id)
        require(film.review_ref == review_ref and type(frame) is int)
        viewer = token_hex(16)
        self.update(film, viewer, 1, frame)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("BEGIN")
            require(
                conn.execute("SELECT viewer FROM live").fetchone() == (self.owner + viewer,)
            )
            return self._moment(conn)[0]

    def current_pause(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return self._moment(conn)[0]

    @contextmanager
    def paused_write(self, pause_id):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            moment, film = self._moment(conn)
            require(pause_id == moment["pause_id"])
            yield conn, moment, film

    def save_feedback(self, pause_id, observation):
        require(self.feedback)
        require(type(observation) is str and observation.strip() and len(observation) <= 2000)
        with self.paused_write(pause_id) as (conn, moment, film):
            try:
                if self.studio:
                    self.studio.media(film)
                else:
                    verify_movie(film, self.movie(film))
            except Exception:  # noqa: BLE001
                raise ValueError("movie_unavailable") from None
            require(self._moment(conn)[0]["pause_id"] == pause_id)
            conn.execute(
                """INSERT INTO observations(play,ref,frame,pause,observation)
                         VALUES(?,?,?,?,?) ON CONFLICT(pause,observation) DO NOTHING""",
                (
                    moment["play_id"],
                    moment["review_ref"],
                    moment["frame"],
                    pause_id,
                    observation,
                ),
            )
            row = conn.execute(
                "SELECT id FROM observations WHERE pause=? AND observation=?",
                (pause_id, observation),
            ).fetchone()
            return {
                "status": "ready",
                "note_id": row[0],
                "review_ref": moment["review_ref"],
                "play_id": moment["play_id"],
                "frame": moment["frame"],
            }

    def list_feedback(self, play_id, *, review_ref=None):
        require(self.feedback)
        film = self.film(play_id)
        require(review_ref is None or film.review_ref == review_ref)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            notes = conn.execute(
                """SELECT id,frame,observation,saved_at AS saved_utc
                                  FROM observations WHERE play=? AND ref=? ORDER BY id""",
                (play_id, film.review_ref),
            )
            return {
                "status": "ready",
                "play_id": play_id,
                "review_ref": film.review_ref,
                "notes": [dict(row) for row in notes],
            }

    def watch_play(self, play_id, frame=None, review_ref=None, *, native=False):
        film = self.film(play_id)
        require(review_ref is None or review_ref == film.review_ref)
        require(frame is None or (type(frame) is int and 0 <= frame < film.frames))
        require(frame is None or review_ref is not None)
        selection = {
            "status": "ready",
            "play_id": play_id,
            "review_ref": film.review_ref,
            **({"frame": frame} if frame is not None else {}),
        }
        if native:
            require(self.studio is not None)
            return selection
        with self.lock:
            if self.server is None:
                self.server = _server(self)
                self.worker = Thread(target=self.server.serve_forever, daemon=True)
                self.worker.start()
        suffix = "" if frame is None else f"#frame={frame}"
        selection["url"] = (
            f"http://127.0.0.1:{self.server.server_port}{self.prefix}{film.viewer}{suffix}"
        )
        return selection

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.worker.join()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM live WHERE substr(viewer,1,32)=?", (self.owner,))


def _server(session):
    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", mime="text/html; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy", "frame-ancestors 'none'; form-action 'none'"
            )
            self.end_headers()
            self.wfile.write(body)

        def selected(self):
            require(
                self.headers.get_all("Host") == [host] and self.path.startswith(session.prefix)
            )
            filename = self.path.removeprefix(session.prefix)
            film = session.film(filename.rpartition("-")[0])
            require(filename == film.viewer)
            return film

        def do_GET(self):
            try:
                film = self.selected()
                if session.studio:
                    return self.reply(
                        200, session.studio.page(film, feedback=session.feedback).encode()
                    )
                other = None
                if len(session.plays) == 2:
                    key = next(k for k in session.plays if k != film.play_id)
                    other = session.reader.load(key)
                page = film_page(film, session.movie(film), other=other, connected=True)
            except Exception:  # noqa: BLE001
                return self.reply(404, b"Review unavailable. Ask chat to reopen this play.")
            self.reply(200, page.encode())

        def do_POST(self):
            if self.headers.get_all("Origin") != ["http://" + host]:
                return self.reply(403)
            try:
                require(self.headers.get_all("Content-Type") == ["application/json"])
                require("Transfer-Encoding" not in self.headers)
                (length,) = self.headers.get_all("Content-Length", [])
                require(length.isascii() and length.isdecimal() and 0 < int(length) <= 512)
                data = json.loads(self.rfile.read(int(length)))
                if session.studio and data == {"read": "feedback"}:
                    film = self.selected()
                    notes = session.list_feedback(film.play_id, review_ref=film.review_ref)
                    return self.reply(200, json.dumps(notes).encode(), "application/json")
                require(set(data) == {"viewer", "sequence", "frame"})
                session.receive(self.selected(), **data)
            except Exception:  # noqa: BLE001
                return self.reply(409)
            self.reply(200)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    host = f"127.0.0.1:{server.server_port}"
    return server
