from statistics import quantiles

import pytest

from kinelab.authority import (
    AuthorityPolicy,
    Event,
    IntervalRule,
    IntervalTrace,
    Limit,
    Sampling,
    Series,
    Trace,
    check_authority,
)
from kinelab.observed_motion import Timebase

CLOCK = Timebase(numerator=1, denominator=60)
EVENT = Event(event_id="handoff", owner="first", side="left", tick=20, path=("a", "b"))
GRID = Sampling(metric_id="drift", unit="mm", ticks=tuple(range(100)), rounding="none")
VALUES = (1.0,) * 100


def policy(*windows, events=(EVENT,), maximum=1.0):
    return AuthorityPolicy(
        project="demo",
        timebase=CLOCK,
        intervals=tuple(
            IntervalRule(
                interval_id=name,
                events=events,
                limits=(Limit(sampling=GRID, maximum=maximum),),
            )
            for name in windows
        ),
    )


def interval(name, event=EVENT, values=VALUES, grid=GRID):
    return IntervalTrace(
        interval_id=name,
        events=(event,),
        series=(Series(sampling=grid, values=values),),
    )


def trace(*intervals):
    return Trace(project="demo", timebase=CLOCK, intervals=intervals)


@pytest.mark.parametrize(
    "change",
    [
        {"owner": "second"},
        {"tick": 21},
        {"side": "right"},
        {"path": ("b", "a")},
        {"event_id": "other"},
    ],
)
def test_improved_drift_cannot_hide_first_changed_event_in_plan_order(change):
    candidate = trace(
        interval("a", EVENT.model_copy(update={"tick": 22})),
        interval("z", EVENT.model_copy(update=change), (0.0,) * 100),
        interval("start"),
    )
    result = check_authority(policy("start", "z", "a"), candidate)
    assert (result.status, result.interval_id) == ("event_mismatch", "z")


def test_unchanged_percentile_cannot_hide_a_single_excessive_sample():
    outlier = VALUES[:-1] + (1.001,)
    assert quantiles(outlier, n=100, method="inclusive")[94] == 1.0
    plan = policy("end")
    assert check_authority(plan, trace(interval("end"))).status == "verified"
    result = check_authority(plan, trace(interval("end", values=outlier)))
    assert (result.status, result.interval_id) == ("limit_exceeded", "end")


@pytest.mark.parametrize(
    "sample",
    [
        interval("end", values=VALUES[:-1]),
        interval("end", values=()),
        interval("end", grid=GRID.model_copy(update={"unit": "cm"})),
        interval("end", grid=GRID.model_copy(update={"ticks": tuple(range(1, 101))})),
    ],
)
def test_incomplete_or_incompatible_samples_are_insufficient(sample):
    assert check_authority(policy("end"), trace(sample)).status == "insufficient"


def test_visual_loop_and_missing_required_trace_are_not_verified():
    visual = AuthorityPolicy(project="loop", timebase=CLOCK, intervals=None)
    assert check_authority(visual, None).status == "inapplicable"
    missing = check_authority(policy("z", "a"), None)
    assert (missing.status, missing.interval_id) == ("insufficient", "z")


@pytest.mark.parametrize(
    "candidate",
    [
        trace(),
        trace(interval("end"), interval("end")),
        trace(interval("end")).model_copy(update={"project": "other"}),
        trace(interval("end")).model_copy(
            update={"timebase": Timebase(numerator=1, denominator=30)}
        ),
        trace(interval("end").model_copy(update={"series": ()})),
    ],
)
def test_unbound_or_missing_evidence_never_verifies(candidate):
    assert check_authority(policy("end"), candidate).status == "insufficient"


def test_a_rounded_series_cannot_serve_as_raw_evidence():
    with pytest.raises(ValueError):
        Sampling(metric_id="drift", unit="mm", ticks=(0,), rounding="nearest")


def test_empty_plan_cannot_silently_disable_checks():
    with pytest.raises(ValueError):
        policy()


@pytest.mark.parametrize("maximum", [2**53, 2**53 + 3])
def test_large_integer_sample_one_above_the_exact_limit_is_blocked(maximum):
    candidate = trace(interval("end", values=VALUES[:-1] + (maximum + 1,)))
    assert check_authority(policy("end", maximum=maximum), candidate).status == "limit_exceeded"


def test_repeated_event_keys_preserve_each_occurrence_in_any_order():
    later = EVENT.model_copy(update={"tick": 21})
    other = EVENT.model_copy(update={"owner": "second"})
    plan = policy("end", events=(EVENT, EVENT, later, other))

    def check(*events):
        actual = interval("end").model_copy(update={"events": events})
        return check_authority(plan, trace(actual)).status

    assert check(other, later, EVENT, EVENT) == "verified"
    assert check(other, later, EVENT) == "event_mismatch"
    assert check(other, later, EVENT, other) == "event_mismatch"
