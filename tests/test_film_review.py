import json
import sys
from fractions import Fraction
from hashlib import sha256

import pytest

from kinelab.event_list import DisplayedSample, EventList, WindowRef
from kinelab.film_view import film_page
from kinelab.films.review import Film, FilmReview, Prediction
from kinelab.observed_motion import Timebase


def sample(key, paired=False):

    return Film(
        play_id=key,
        title="Turn <left>",
        description="The partner follows.",
        evidence_revision="c" * 64,
        source_sha256=sha256(b"original").hexdigest(),
        events=EventList(
            window=WindowRef(
                project="demo", recording_id=key, revision="r1", interval_id="all"
            ),
            source_timebase=Timebase(numerator=1, denominator=30),
            samples=(
                DisplayedSample(displayed_sample=15, seconds=Fraction(1, 2), source_tick=15),
            ),
        ),
        frames=60,
        fps=Fraction(30),
        finding="One source only.",
        prediction=Prediction(
            first_frame=20,
            movie_sha256=sha256(b"paired").hexdigest(),
            checkpoint_sha256="d" * 64,
        )
        if paired
        else None,
    )


def test_switch_cannot_cite_previous_prediction_or_fallback_after_failed_open():

    films = {"turn": sample("turn", True), "walk": sample("walk")}
    reader = FilmReview(films.get, project="demo")
    first = reader.open_play("turn")
    assert first["mode"] == "comparison"
    assert "finding" not in first
    ref = first["review_ref"]
    assert reader.cite_moment(ref, 19)["stage"] == "opening"
    assert reader.cite_moment(ref, 20)["stage"] == "prediction"
    second = reader.open_play("walk")
    assert second["mode"] == "source_only"
    assert reader.inspect_play(ref)["status"] == "unavailable"
    assert reader.open_play("absent")["status"] == "unavailable"
    assert reader.inspect_play(second["review_ref"])["status"] == "unavailable"
    assert reader.open_play("walk", ref)["status"] == "unavailable"


def test_reopen_rechecks_host_and_binds_reference_to_evidence_and_cut():

    film = sample("turn", True)
    films = {"turn": film}
    ref = FilmReview(films.get, project="demo").open_play("turn")["review_ref"]
    fresh = FilmReview(films.get, project="demo")
    assert fresh.open_play("turn", ref)["review_ref"] == ref
    assert fresh.inspect_play(ref)["finding"] == "One source only."
    for replacement in [
        None,
        sample("walk"),
        film.model_copy(update={"evidence_revision": "e" * 64}),
    ]:
        films["turn"] = replacement
        assert fresh.inspect_play(ref)["status"] == "unavailable"
        films["turn"] = film
        assert fresh.inspect_play(ref)["status"] == "unavailable"
        fresh.open_play("turn", ref)


def test_citation_is_on_exact_clock_and_does_not_invent_observations():

    reader = FilmReview({"walk": sample("walk")}.get, project="demo")
    ref = reader.open_play("walk")["review_ref"]
    hit = reader.cite_moment(ref, 15)
    assert hit["stage"] == "source" and hit["seconds"] == "1/2"
    assert hit["sample"]["source_tick"] == 15
    assert reader.cite_moment(ref, 14)["sample"] is None
    for invalid in (-1, 60, True, 3.5):
        reader.open_play("walk", ref)
        assert reader.cite_moment(ref, invalid)["status"] == "unavailable"


def test_bad_clock_is_refused():

    data = sample("turn").model_dump()
    with pytest.raises(ValueError):
        Film(**{**data, "fps": Fraction(60)})


def test_sheet_embeds_only_verified_movie_and_escapes_labels():
    import hashlib

    film = sample("turn")
    with pytest.raises(ValueError):
        film_page(film, b"swapped")
    movie = b"synthetic movie"
    film = film.model_copy(update={"source_sha256": hashlib.sha256(movie).hexdigest()})
    html = film_page(film, movie)
    assert "Turn &lt;left&gt;" in html and "Turn <left>" not in html
    assert film.review_ref in html and "data:video/mp4;base64," in html
    with pytest.raises(ValueError):
        film_page(
            film.model_copy(update={"prediction": sample("turn", True).prediction}), movie
        )


def test_pause_is_shared_but_only_current_feedback_survives_restarts(tmp_path):
    from kinelab.film_session import FilmSession

    films = {"turn": sample("turn", True), "walk": sample("walk")}
    db = tmp_path / "review.db"

    def connect():
        return FilmSession(
            films.get,
            tuple(films),
            db,
            lambda film: b"paired" if film.prediction else b"original",
            project="demo",
            operator="one",
            feedback=True,
        )

    viewer, chat = connect(), connect()
    turn = films["turn"]
    viewer.update(turn, "one", 1, None)
    with pytest.raises(ValueError):
        chat.current_pause()
    viewer.update(turn, "one", 2, 21)
    moment = chat.current_pause()
    assert moment["stage"] == "prediction" and moment["frame"] == 21
    key = moment["pause_id"]
    original = "The turn feels early.\nWatch both players."
    with pytest.raises(ValueError):
        chat.save_feedback(key, " ")
    saved = chat.save_feedback(key, original)
    assert chat.save_feedback(key, original) == saved
    viewer.update(turn, "one", 3, None)
    with pytest.raises(ValueError):
        chat.save_feedback(key, "after resume")
    with pytest.raises(ValueError):
        viewer.update(turn, "one", 2, 21)
    viewer.update(films["walk"], "two", 1, 18)
    with pytest.raises(ValueError):
        viewer.update(turn, "one", 4, 9)
    assert chat.current_pause()["play_id"] == "walk"
    assert connect().list_feedback("walk")["notes"] == []
    notes = connect().list_feedback("turn")["notes"]
    assert len(notes) == 1 and notes[0]["observation"] == original and notes[0]["frame"] == 21
    films["turn"] = turn.model_copy(update={"evidence_revision": "e" * 64})
    assert connect().list_feedback("turn")["notes"] == []
    del films["walk"]
    with pytest.raises(ValueError):
        chat.current_pause()


def test_live_review_only_accepts_local_current_pauses(tmp_path):
    import hashlib
    from contextlib import closing
    from http.client import HTTPConnection
    from urllib.parse import urlsplit

    from kinelab.film_session import FilmSession

    blob = b"movie"
    film = sample("turn").model_copy(update={"source_sha256": hashlib.sha256(blob).hexdigest()})
    films = {"turn": film}
    with FilmSession(
        films.get, ("turn",), tmp_path / "db", lambda _: blob, project="demo", operator="one"
    ) as live:
        url = urlsplit(live.watch_play("turn")["url"])

        def call(method, path, origin="", frame=0):
            with closing(HTTPConnection(url.hostname, url.port, timeout=5)) as client:
                client.request(
                    method,
                    path,
                    json.dumps({"viewer": "a" * 32, "sequence": 1, "frame": frame}),
                    {"Origin": origin, "Content-Type": "application/json"},
                )
                res = client.getresponse()
                return res.status, res.read()

        status, html = call("GET", url.path)
        assert status == 200 and b"Copy for chat" not in html
        origin = "http://" + url.netloc
        assert call("POST", url.path, "https://elsewhere.invalid")[0] == 403
        assert call("POST", "/", origin)[0] != 200
        for bad in [True, -1, 60, 0.5]:
            assert call("POST", url.path, origin, bad)[0] != 200
        assert call("POST", url.path, origin, 19)[0] == 200
        assert live.current_pause()["frame"] == 19
        films.clear()
        assert call("GET", url.path)[0] != 200


def test_studio_rejects_wrong_sources_and_incomplete_tracks():
    from hashlib import sha256

    from kinelab.film_studio import FilmStudio

    film = sample("walk").model_copy(update={"source_sha256": sha256(b"video").hexdigest()})
    tracks = [[[[0, 1, 2]] * 17] * 31 for _ in range(2)]
    studio = FilmStudio('{"studio":true}', lambda _: b"video", lambda _: tracks)
    assert studio.data(film, 0)["first"] is None
    assert studio.data(film, 1)["part"] == "dmlkZW8="
    assert "<left>" not in studio.page(film)
    for index in (True, -1, 2):
        with pytest.raises(ValueError):
            studio.data(film, index)
    with pytest.raises(ValueError):
        studio.data(sample("walk"), 1)
    tracks[1].pop()
    with pytest.raises(ValueError):
        studio.data(film, 0)


def test_scoped_restart(tmp_path, capsys):
    from kinelab.film_cli import film_main
    from kinelab.film_session import FilmSession

    films = {"turn": sample("turn")}

    def connect(operator="one", project="demo"):
        return FilmSession(
            films.get,
            ("turn",),
            tmp_path / "db",
            lambda film: b"paired" if film.prediction else b"original",
            project=project,
            operator=operator,
            feedback=True,
        )

    with connect() as session:
        ref = session.film("turn").review_ref
        args = ["pause", "turn", ref, "15"]
        assert film_main(session, args + ["--json"]) == 0
        moment = json.loads(capsys.readouterr().out)
        assert moment["seconds"] == "1/2"
        with connect("two") as other, pytest.raises(ValueError):
            other.current_pause()
        assert film_main(session, ["save", moment["pause_id"], "Late turn"]) != 0
        assert session.list_feedback("turn")["notes"] == []
        session.save_feedback(moment["pause_id"], "Late turn")
    with connect() as reopened, connect("two") as other, connect(project="other") as wrong:
        assert reopened.list_feedback("turn")["notes"][0]["frame"] == 15
        assert other.list_feedback("turn")["notes"] == []
        with pytest.raises(ValueError):
            wrong.film("turn")
        films["turn"] = sample("turn", True)
        assert film_main(reopened, args) != 0
        assert reopened.list_feedback("turn")["notes"] == []


def test_terminal_restart_and_revocation(tmp_path, monkeypatch, capsys):
    from kinelab.cli import main

    registry = tmp_path / "projects.toml"
    registry.write_text(
        'schema="projects-v1"\n[projects.demo]\nroot="."\npolicy_version="v1"\ncapabilities=["motion","feedback"]\noperator="one"\nplays=["turn"]\n'
    )
    film = sample("turn")
    (tmp_path / "turn.json").write_text(film.model_dump_json())
    (tmp_path / "turn.mp4").write_bytes(b"original")

    def run(*args, expected=0):
        monkeypatch.setattr(
            sys, "argv", ["kinelab", "film", str(registry), "demo", *args, "--json"]
        )
        assert main() == expected
        return json.loads(capsys.readouterr().out)

    ref = run("open", "turn")["review_ref"]
    pause = run("pause", "turn", ref, "15")
    run("save", pause["pause_id"], "Late turn", "--confirm")
    note = run("notes", "turn")["notes"][0]
    assert run("cite", "turn", ref, str(note["frame"]))["sample"]["source_tick"] == 15
    registry.write_text(registry.read_text().replace('"motion","feedback"', '"coverage"'))
    assert run("notes", "turn", expected=1)["status"] == "unavailable"
