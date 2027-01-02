import json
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
