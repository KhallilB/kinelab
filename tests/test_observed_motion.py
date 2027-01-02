import pytest
from pydantic import ValidationError

from kinelab.observed_motion import MotionObservation, Timebase, normalize_observation
from kinelab.pairing import Coverage

COVERAGE = Coverage.model_validate(
    {
        "schema": "coverage-v1",
        "split": "validation",
        "dataset_sha256": "a" * 64,
        "evaluator_sha256": "b" * 64,
        "windows": ["stop-1", "robot-1"],
    }
)

STOP = {
    "metadata": {
        "source_id": "synthetic-frames",
        "recording_id": "stop-demo",
        "interval_id": "stop-1",
        "coordinate_frame": {
            "frame_id": "stage",
            "origin": "stage-center",
            "axes": ("right", "up", "forward"),
            "handedness": "right",
            "length_unit": "m",
        },
        "action": {"kind": "stop", "actor_id": "figure"},
        "metrics": ({"metric_id": "speed", "unit": "m/s"},),
    },
    "timebase": {"numerator": 1001, "denominator": 30_000},
    "start_tick": 30,
    "end_tick": 36,
    "events": ({"event_id": "heel-contact", "tick": 33},),
}

ROBOT = {
    "metadata": {
        "source_id": "synthetic-sensor",
        "recording_id": "arm-demo",
        "interval_id": "robot-1",
        "coordinate_frame": {
            "frame_id": "robot-base",
            "origin": "mount",
            "axes": ("forward", "left", "up"),
            "handedness": "right",
            "length_unit": "mm",
        },
        "action": {"kind": "reach", "actor_id": "arm"},
        "metrics": ({"metric_id": "force", "unit": "N"},),
    },
    "timebase": {"numerator": 1, "denominator": 1000},
    "start_tick": 8,
    "end_tick": 12,
    "events": ({"event_id": "grip", "tick": 11},),
}


@pytest.mark.parametrize(
    ("raw", "interval_id", "length_unit", "metric_unit", "expected_ticks"),
    [
        (STOP, "stop-1", "m", "m/s", (30_030, 33_033, 36_036)),
        (ROBOT, "robot-1", "mm", "N", (240, 330, 360)),
    ],
    ids=["stop", "robot"],
)
def test_normalization_preserves_interval_units_and_exact_event_time(
    raw, interval_id, length_unit, metric_unit, expected_ticks
):
    source = MotionObservation.model_validate(raw)
    destination = Timebase(numerator=1, denominator=30_000)

    observation = normalize_observation(source, COVERAGE, destination)

    assert (observation.start_tick, observation.events[0].tick, observation.end_tick) == (
        expected_ticks
    )
    assert observation.timebase == destination
    assert observation.metadata.interval_id == interval_id
    assert observation.metadata.coordinate_frame.length_unit == length_unit
    assert observation.metadata.metrics[0].unit == metric_unit
    assert observation.metadata == source.metadata
    assert observation.events[0].event_id == source.events[0].event_id


def test_missing_source_clock_is_rejected():
    raw = {key: value for key, value in STOP.items() if key != "timebase"}

    with pytest.raises(ValidationError, match="timebase"):
        MotionObservation.model_validate(raw)


def test_units_without_a_standard_code_are_rejected():
    metadata = STOP["metadata"] | {"metrics": ({"metric_id": "speed", "unit": "units"},)}

    with pytest.raises(ValidationError, match="unit"):
        MotionObservation.model_validate(STOP | {"metadata": metadata})


@pytest.mark.parametrize(
    "changed",
    [
        {"events": ({"event_id": "heel-contact", "tick": 31},)},
        {"start_tick": 31},
    ],
    ids=["event", "interval"],
)
def test_boundary_between_destination_ticks_is_rejected(changed):
    source = MotionObservation.model_validate(STOP | changed)
    destination = Timebase(numerator=1, denominator=10_000)

    with pytest.raises(ValueError, match="nonrepresentable_boundary"):
        normalize_observation(source, COVERAGE, destination)


def test_an_interval_outside_the_coverage_is_rejected():
    metadata = STOP["metadata"] | {"interval_id": "unlisted-stop"}
    source = MotionObservation.model_validate(STOP | {"metadata": metadata})

    with pytest.raises(ValueError, match="interval_outside_coverage"):
        normalize_observation(source, COVERAGE, source.timebase)


def test_repeated_axis_names_are_rejected():
    frame = STOP["metadata"]["coordinate_frame"] | {"axes": ("up", "up", "up")}
    metadata = STOP["metadata"] | {"coordinate_frame": frame}

    with pytest.raises(ValidationError, match="axes"):
        MotionObservation.model_validate(STOP | {"metadata": metadata})


def test_repeated_event_ids_at_different_ticks_are_rejected():
    events = STOP["events"] + ({"event_id": "heel-contact", "tick": 35},)

    with pytest.raises(ValidationError, match="duplicate_event_id"):
        MotionObservation.model_validate(STOP | {"events": events})


@pytest.mark.parametrize(
    ("metrics", "error"),
    [
        ((), "too_short"),
        (
            ({"metric_id": "speed", "unit": "m/s"}, {"metric_id": "speed", "unit": "mm/s"}),
            "duplicate_metric_id",
        ),
    ],
    ids=["empty", "duplicate-id"],
)
def test_metrics_have_at_least_one_unambiguous_declaration(metrics, error):
    metadata = STOP["metadata"] | {"metrics": metrics}

    with pytest.raises(ValidationError) as raised:
        MotionObservation.model_validate(STOP | {"metadata": metadata})

    assert error in str(raised.value.errors())
