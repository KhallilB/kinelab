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
