import json

import pytest
from pydantic import ValidationError

from kinelab.quality import (
    Limit,
    QualityPlan,
    Reading,
    Visibility,
    check_quality,
)

ACTORS = ("left", "right")
LIMITS = (
    Limit(family="floor", unit="cm", direction="maximum", value=2),
    Limit(family="reprojection", unit="px", direction="maximum", value=4),
    Limit(family="recovery", unit="s", direction="maximum", value=1),
    Limit(family="clearance", unit="mm", direction="minimum", value=30),
)
PLAN = QualityPlan(
    actors=ACTORS, start_frame=20, end_frame=40, max_hidden_frames=10, limits=LIMITS
)
READINGS = tuple(
    Reading(actor=actor, family=rule.family, unit=rule.unit, value=rule.value)
    for actor in ACTORS
    for rule in LIMITS
)


def span(actor, start=20, end=40, visible=True):
    return Visibility(actor=actor, start_frame=start, end_frame=end, visible=visible)


VISIBLE = tuple(span(actor) for actor in ACTORS)


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize(
    "intervals, expected",
    [
        ([(20, 30, False), (30, 40, True)], "passed"),
        ([(20, 25, False), (25, 31, False), (31, 40, True)], "blocked"),
        ([(20, 25, False), (25, 26, True), (26, 32, False), (32, 40, True)], "passed"),
    ],
)
def test_consecutive_hidden_frames_for_either_actor(actor, intervals, expected):
    other = next(item for item in VISIBLE if item.actor != actor)
    visibility = (other, *(span(actor, *args) for args in reversed(intervals)))
    result = check_quality(PLAN, visibility, READINGS)
    assert result.status == expected
    assert result.families["visibility"].failed == int(expected == "blocked")


def test_runs_do_not_cross_actors():
    visibility = (
        span("left", 20, 30),
        span("left", 30, 40, False),
        span("right", 20, 30, False),
        span("right", 30, 40),
    )
    assert check_quality(PLAN, visibility, READINGS).status == "passed"


@pytest.mark.parametrize("rule", LIMITS)
def test_missing_and_failed_readings_are_disjoint(rule):
    remaining = tuple(item for item in READINGS if item.family != rule.family)
    failed = Reading(
        actor="left",
        family=rule.family,
        unit=rule.unit,
        value=rule.value + (1 if rule.direction == "maximum" else -1),
    )
    result = check_quality(PLAN, VISIBLE, (*remaining, failed))
    assert result.status == "blocked"
    coverage = result.families[rule.family]
    assert (coverage.required, coverage.observed, coverage.missing, coverage.failed) == (
        2,
        1,
        1,
        1,
    )
    assert result.families["visibility"].observed == 2


def test_wrong_units_cannot_pass_a_numeric_comparison():
    changed = Reading(actor="right", family="clearance", unit="cm", value=30)
    result = check_quality(PLAN, VISIBLE, (*READINGS[:-1], changed))
    assert result.status == "blocked"
    coverage = result.families["clearance"]
    assert (coverage.unit_mismatch, coverage.failed, coverage.missing) == (1, 0, 0)


def test_missing_visibility_is_not_a_visible_or_hidden_frame():
    result = check_quality(PLAN, (span("left", 21, 40, False),), READINGS)
    assert result.status == "blocked"
    coverage = result.families["visibility"]
    assert (coverage.missing, coverage.failed) == (2, 0)


@pytest.mark.parametrize(
    "visibility, readings",
    [
        ((*VISIBLE, span("left", 24, 25)), READINGS),
        ((*VISIBLE, span("extra")), READINGS),
        ((span("left", 19, 40),), READINGS),
        (VISIBLE, (*READINGS, READINGS[0])),
    ],
)
def test_ambiguous_or_unplanned_inputs_are_invalid(visibility, readings):
    with pytest.raises(ValueError):
        check_quality(PLAN, visibility, readings)


@pytest.mark.parametrize(
    "changes",
    [
        {"actors": ("left", "left")},
        {"limits": LIMITS[:-1]},
        {"limits": (*LIMITS, LIMITS[0])},
        {"max_hidden_frames": -1},
    ],
)
def test_incomplete_or_ambiguous_plan_is_invalid(changes):
    with pytest.raises(ValidationError):
        QualityPlan.model_validate(PLAN.model_dump() | changes)


@pytest.mark.parametrize("start,end", [(24, 24), (24, 23)])
def test_visibility_requires_nonempty_forward_spans(start, end):
    with pytest.raises(ValidationError):
        span("left", start, end)


@pytest.mark.parametrize(
    "direction, limit, measured",
    [("maximum", 2**53, 2**53 + 1), ("minimum", 2**53 + 1, 2**53)],
)
def test_json_integer_one_beyond_limit_blocks_pair(direction, limit, measured):
    plan_data = PLAN.model_dump()
    plan_data["limits"][-1].update(direction=direction, value=limit)
    plan = QualityPlan.model_validate_json(json.dumps(plan_data))
    readings = tuple(
        Reading.model_validate_json(
            json.dumps({"actor": actor, "family": "clearance", "unit": "mm", "value": value})
        )
        for actor, value in (("left", limit), ("right", measured))
    )
    other = tuple(item for item in READINGS if item.family != "clearance")
    result = check_quality(plan, VISIBLE, (*other, *readings))
    assert result.status == "blocked"
    assert result.families["clearance"].failed == 1


@pytest.mark.parametrize("quantity", [LIMITS[0], READINGS[0]])
@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), -float("inf")])
def test_json_rejects_boolean_and_nonfinite_quantities(quantity, value):
    with pytest.raises(ValidationError):
        type(quantity).model_validate_json(json.dumps(quantity.model_dump() | {"value": value}))
