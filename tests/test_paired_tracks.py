import json
from fractions import Fraction
from hashlib import sha256
from io import BytesIO

import pytest

from kinelab.event_list import EventList, WindowRef
from kinelab.film_studio import MARKER, FilmStudio
from kinelab.films.review import Film, Prediction
from kinelab.observed_motion import Timebase
from kinelab.paired_tracks import read_pair, read_prediction, studio_rig

np = pytest.importorskip("numpy")


def archive(**fields):
    stream = BytesIO()
    np.savez_compressed(stream, **fields)
    return stream.getvalue()


@pytest.fixture
def fields():
    return {
        "t0": 0,
        "t1": 0,
        "ok0": np.ones(4, dtype=bool),
        "ok1": np.ones(4, dtype=bool),
        "network0": np.arange(192, dtype=float).reshape(4, 16, 3),
        "network1": np.arange(192, 384, dtype=float).reshape(4, 16, 3),
    }


def test_studio_consumes_tracks_and_prediction(fields):
    pair = read_pair(archive(**fields), 4)
    predicted = pair.copy()
    predicted[1, 2:, 1, 2] += 10
    poses = read_prediction(archive(reference=pair, poses=predicted), 4, 2)
    film = Film(
        play_id="step",
        title="Step",
        description="Turn",
        source_sha256=sha256(b"video").hexdigest(),
        evidence_revision="a" * 64,
        frames=6,
        fps=Fraction(30),
        finding="Example",
        prediction=Prediction(first_frame=4, checkpoint_sha256="b" * 64, movie_sha256="c" * 64),
        events=EventList(
            window=WindowRef(
                project="demo", recording_id="step", revision="one", interval_id="all"
            ),
            source_timebase=Timebase(numerator=1, denominator=30),
            samples=(),
        ),
    )
    studio = FilmStudio(MARKER, lambda _: b"video", lambda _: studio_rig(poses))
    payload = json.loads(studio.page(film))["payload"]
    assert payload["tracks"] == studio.data(film, 0)["tracks"]
    assert payload["first"] == 4
    left, right = payload["tracks"]
    assert left[0][0] == [30, 32, -31]
    assert left[0][1:] == [
        [3 * i, 3 * i + 2, -3 * i - 1]
        for i in (1, 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14, 11, 15)
    ]
    assert right[2][1] == [291, 303, -292]
    with pytest.raises(ValueError, match="incomplete_tracks"):
        studio.details(film.model_copy(update={"frames": 8}))


@pytest.mark.parametrize(
    "case", ["missing", "offset", "mask", "short", "integer", "nan", "wrong_shape", "bad_start"]
)
def test_incomplete_pair(fields, case):
    if case == "missing":
        del fields["network1"]
    elif case == "offset":
        fields["t1"] = 1
    elif case == "mask":
        fields["ok0"][1] = False
    elif case == "short":
        fields["ok1"] = fields["ok1"][:-1]
    elif case == "integer":
        fields["network0"] = fields["network0"].astype(int)
    elif case == "nan":
        fields["network1"][2, 3, 0] = np.nan
    elif case == "bad_start":
        fields["t0"] = False
    else:
        fields["network0"] = fields["network0"][:, :15]
    with pytest.raises(ValueError, match="invalid_pair"):
        read_pair(archive(**fields), 4)


@pytest.mark.parametrize("first", [0, 4, True, 1.5])
def test_invalid_cut(fields, first):
    pair = read_pair(archive(**fields), 4)
    with pytest.raises(ValueError, match="invalid_pair"):
        read_prediction(archive(reference=pair, poses=pair), 4, first)


def test_prediction_requires_exact_prefix_and_changed_suffix(fields):
    pair = read_pair(archive(**fields), 4)
    for delta in (0, 1):
        poses = pair.copy()
        poses[0, 1, 0, 0] += delta
        poses[1, 3, 0, 0] += delta
        with pytest.raises(ValueError, match="invalid_pair"):
            read_prediction(archive(reference=pair, poses=poses), 4, 2)


def test_invalid_rig(fields):
    pair = read_pair(archive(**fields), 4)
    for bad in (pair[:1], pair[:, :, :15], pair.astype(int), np.full_like(pair, np.inf)):
        with pytest.raises(ValueError, match="invalid_pair"):
            studio_rig(bad)
