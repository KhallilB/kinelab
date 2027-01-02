import json
import sqlite3
from contextlib import closing
from fractions import Fraction

import pytest

from kinelab.event_list import EventList, WindowRef
from kinelab.film_review import Film
from kinelab.film_session import FilmSession
from kinelab.motion_project import MotionProject, TrackReport
from kinelab.observed_motion import Timebase


@pytest.fixture
def journal(tmp_path, request):
    plays = getattr(request, "param", ("turn",))
    registry = tmp_path / "projects.toml"
    registry.write_text(f"""schema="projects-v1"
[projects.demo]
root="."
policy_version="v1"
capabilities=["motion","feedback"]
operator="one"
plays={json.dumps(plays)}
""")
    film = Film(
        play_id="turn",
        title="Turn",
        description="",
        finding="",
        frames=60,
        fps=Fraction(30),
        source_sha256="a" * 64,
        evidence_revision="b" * 64,
        events=EventList(
            window=WindowRef(
                project="demo", recording_id="turn", revision="v1", interval_id="all"
            ),
            source_timebase=Timebase(numerator=1, denominator=30),
            samples=(),
        ),
    )
    path = tmp_path / "review.db"

    def reopen():
        session = FilmSession(
            {"turn": film}.get, plays, path, None, project="demo", operator="one", feedback=True
        )
        return MotionProject(
            registry,
            "demo",
            session,
            lambda: {"step": "Step"},
            lambda _: TrackReport(31, 2, (), (), {}),
            None,
            None,
            None,
        )

    project = reopen()
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE live(id INTEGER PRIMARY KEY CHECK(id=1),viewer TEXT,seq INTEGER,
          play TEXT,ref TEXT,frame INTEGER,pause TEXT,seen REAL);
        CREATE TABLE observations(id INTEGER PRIMARY KEY,play TEXT,ref TEXT,frame INTEGER,
          pause TEXT,observation TEXT,saved_at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(pause,observation));
        CREATE TABLE motion_labels(project TEXT,ref TEXT,catalog TEXT,frame INTEGER,code TEXT,
          saved_at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(project,ref,catalog,frame,code));
        CREATE TABLE launches(request TEXT);
        INSERT INTO launches VALUES('old');
        INSERT INTO live(id,play) VALUES(1,'turn');
        """)
        for ref in (film.review_ref, "0" * 64):
            db.execute(
                "INSERT INTO observations(play,ref,frame,pause,observation) VALUES('turn',?,15,?,'Early')",
                (ref, ref[:32]),
            )
            db.execute(
                "INSERT INTO motion_labels(project,ref,catalog,frame,code) VALUES('demo',?,?,15,'step')",
                (ref, project.catalog_ref),
            )
        db.execute(
            "INSERT INTO motion_labels(project,ref,catalog,frame,code) VALUES('demo',?,?,16,'step')",
            (film.review_ref, "1" * 64),
        )
    return path, project, reopen


def test_explicit_import_reopens_current_notes_and_labels_once(journal):
    path, p, reopen = journal
    before = path.read_bytes()
    assert p.session.list_feedback("turn")["notes"] == []
    for count in (1, 0):
        assert p.session.import_legacy_journal(path, p, operator="one") == {
            "notes": count,
            "labels": count,
        }
        p = reopen()
    assert before == path.read_bytes()
    assert [n["observation"] for n in p.session.list_feedback("turn")["notes"]] == ["Early"]
    assert p.list_labels("turn")["labels"] == [
        {"frame": 15, "code": "step", "movement": "Step"}
    ]
    with closing(sqlite3.connect(p.session.db)) as db:
        assert not db.execute("SELECT * FROM live").fetchall()
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='launches'").fetchall()


@pytest.mark.parametrize(
    "failure", ["operator", "permission", "catalog", "frame", "code", "missing"]
)
def test_refusal_preserves_both_journals(journal, failure):
    path, p, _ = journal
    if failure == "permission":
        p.registry.write_text(p.registry.read_text().replace(',"feedback"', ""))
    if failure == "catalog":
        p.catalog = lambda: {"step": "Changed"}
    if failure in ("frame", "code"):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "UPDATE motion_labels SET frame=60"
                if failure == "frame"
                else "UPDATE motion_labels SET code='unknown'"
            )
    if failure == "missing":
        path = path.with_name("missing.db")
    before = path.read_bytes() if path.exists() else None
    with pytest.raises(ValueError):
        p.session.import_legacy_journal(
            path, p, operator="two" if failure == "operator" else "one"
        )
    assert (path.read_bytes() if path.exists() else None) == before
    with closing(sqlite3.connect(p.session.db)) as db:
        assert not db.execute("SELECT * FROM observations").fetchall()
        assert not db.execute("SELECT * FROM motion_labels").fetchall()


def test_conflicting_pause_does_not_overwrite_existing_note(journal):
    path, p, _ = journal
    with (
        closing(sqlite3.connect(path)) as old,
        closing(sqlite3.connect(p.session.db)) as dest,
        dest,
    ):
        play, ref, pause, text = old.execute(
            "SELECT play,ref,pause,observation FROM observations WHERE id=1"
        ).fetchone()
        dest.execute(
            "INSERT INTO observations(play,ref,frame,pause,observation) VALUES(?,?,10,?,?)",
            (play, ref, pause, text),
        )
    with pytest.raises(ValueError):
        p.session.import_legacy_journal(path, p, operator="one")
    assert [note["frame"] for note in p.session.list_feedback("turn")["notes"]] == [10]
    assert p.list_labels("turn")["labels"] == []


def test_notes_only_legacy_database(journal):
    path, p, _ = journal
    with closing(sqlite3.connect(path)) as old:
        old.execute("DROP TABLE motion_labels")
    assert p.session.import_legacy_journal(path, p, operator="one") == {"notes": 1, "labels": 0}


@pytest.mark.parametrize("journal", [("missing", "turn")], indirect=True)
def test_unavailable_play_does_not_block_current_records(journal):
    path, p, reopen = journal
    assert p.session.import_legacy_journal(path, p, operator="one") == {"notes": 1, "labels": 1}
    fresh = reopen()
    assert fresh.session.list_feedback("turn")["notes"][0]["observation"] == "Early"
    assert fresh.list_labels("turn")["labels"][0]["code"] == "step"


@pytest.mark.parametrize("failure", ["empty", "changed"])
def test_no_available_revision_or_late_change_rolls_back(journal, failure):
    path, p, _ = journal
    film = p.session.film("turn")
    if failure == "empty":
        p.session.reader.resolve = lambda _: None
    else:
        catalog = p.catalog
        calls = 0

        def changing_catalog():
            nonlocal calls
            calls += 1
            if calls == 2:
                p.session.reader.resolve = lambda _: film.model_copy(
                    update={"evidence_revision": "f" * 64}
                )
            return catalog()

        p.catalog = changing_catalog
    with pytest.raises(ValueError):
        p.session.import_legacy_journal(path, p, operator="one")
    with closing(sqlite3.connect(p.session.db)) as db:
        assert not db.execute("SELECT * FROM observations").fetchall()
        assert not db.execute("SELECT * FROM motion_labels").fetchall()
