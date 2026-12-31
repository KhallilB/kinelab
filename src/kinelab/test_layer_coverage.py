from dataclasses import replace
from fractions import Fraction
from hashlib import sha256

import pytest

from kinelab.event_list import ObservedAction
from kinelab.layer_coverage import LayerClock, LayerPlan, compare_layers, map_pose
from kinelab.mapping import replay_mapping
from kinelab.observed_motion import Action, Timebase

PROFILE = b"""schema = "mapping-v1"
source_unit = "1"
target_unit = "1"
conversion = "identity"
timebase = {numerator = 1, denominator = 6}

[columns]
interval_id = "facing"
metric_id = "layer"
tick = "tick"
value = "frame"
unit = "unit"
"""
FRONT = LayerClock(name="front", frames=3, fps=3, offset=0)
BACK = LayerClock(name="back", frames=4, fps=2, offset=0)
PLAN = LayerPlan(hz=6, start=0, stop=12, facings=("left", "right"), layers=(FRONT, BACK))


def export(stop=12, *, reset=False, facings=PLAN.facings):
    rows = ["facing,layer,tick,frame,unit"]
    back = "000111000111" if reset else "000111222333"
    for face in facings:
        for tick in reversed(range(stop)):
            rows.append(f"{face},front,{tick},{'001122001122'[tick]},1")
            rows.append(f"{face},back,{tick},{back[tick]},1")
    return replay_mapping(
        PROFILE, "\n".join(rows).encode(), expected_sha256=sha256(PROFILE).hexdigest()
    )


@pytest.mark.parametrize("shared, before", [(False, 2), (True, 0)])
def test_reset_at_foreground_wrap_survives_matched_coverage(shared, before):
    result = compare_layers(PLAN, export(reset=shared), export(reset=True))
    assert result.coverage.status == "matched"
    assert result.coverage.expected == 24
    difference = result.first_difference
    assert difference is not None
    assert (difference.tick, difference.layer, difference.facing) == (6, "back", "left")
    assert (difference.planned, difference.baseline, difference.candidate) == (2, before, 0)
    assert "tick 6" in result.summary()


def test_control_reports_only_coverage_and_observed_frame_agreement():
    result = compare_layers(PLAN, export(), export())
    assert result.coverage.status == "matched"
    assert result.model_dump(mode="json")["first_difference"] is None
    assert "24" in result.summary()
    assert "matched" in result.summary()
    assert "No frame difference" in result.summary()


@pytest.mark.parametrize(
    "partial, missing",
    [
        (export(6), 12),
        (export(facings=("left",)), 12),
        (replace(export(), rows=()), 24),
        (replace(export(), rows=export().rows[1:]), 1),
    ],
)
def test_shared_omissions_block_coverage(partial, missing):
    result = compare_layers(PLAN, partial, partial)
    assert result.coverage.status == "blocked"
    assert result.coverage.baseline.missing == result.coverage.candidate.missing == missing
    assert "No frame difference" not in result.summary()


def test_shifted_start_and_missing_mapping():
    delayed = LayerClock(name="back", frames=4, fps=2, offset=1)
    assert delayed.frame_at(3, hz=6) == 0
    assert delayed.frame_at(4, hz=6) == 1
    assert BACK.frame_at(3, hz=6) == 1
    with pytest.raises(ValueError, match="missing_clock"):
        compare_layers(PLAN, export(), replace(export(), profile=None))


def test_trim_keeps_only_exact_source_matches_and_all_actors():
    actions = tuple(
        ObservedAction(event_id="touch", action=Action(kind="tap", actor_id=actor))
        for actor in ("a", "b")
    )

    def pose(index, clock):
        return map_pose(index, lead_in=12, hz=6, source=clock, events={4: actions})

    clock = Timebase(numerator=1, denominator=2)
    first = pose(0, clock)
    assert (first.displayed_sample, first.seconds, first.source_tick) == (0, Fraction(2), 4)
    assert first.actions == actions
    for index in (1, 2):
        sample = pose(index, clock)
        assert sample.source_tick is None and not sample.actions
    with pytest.raises(ValueError, match="missing_clock"):
        pose(0, None)


def test_partial_extra_facing_cannot_be_dropped():
    full = export()
    extra = export(facings=("other",)).rows[0]
    result = compare_layers(PLAN, full, replace(full, rows=(*full.rows, extra)))
    assert result.coverage.status == "blocked"
    assert result.coverage.candidate.unexpected == 1


def test_refuse_between_tick_observations():
    full = export()
    between = replace(full.rows[0], seconds=Fraction(1, 12))
    with pytest.raises(ValueError, match="unaligned_tick"):
        compare_layers(PLAN, full, replace(full, rows=(between,)))


@pytest.mark.parametrize(
    "index, lead_in, hz",
    [
        (True, 0, 6),
        (0, False, 6),
        (0, 0, True),
        (0.5, 0, 6),
        (0, 0.5, 6),
        (0, 0, 6.0),
        (-1, 0, 6),
        (0, -1, 6),
        (0, 0, 0),
    ],
)
def test_pose_rejects_invalid_clock_inputs(index, lead_in, hz):
    with pytest.raises(ValueError, match="invalid_clock"):
        map_pose(
            index,
            lead_in=lead_in,
            hz=hz,
            source=Timebase(numerator=1, denominator=2),
            events={},
        )


def test_workspace_sample_reports_shared_gap_and_reset():
    import runpy
    from pathlib import Path

    example = Path(__file__).parents[2] / "examples/compare_layers.py"
    samples = runpy.run_path(str(example))["examples"]()
    assert samples["short"].coverage.baseline.missing == 12
    assert samples["short"].coverage.candidate.missing == 12
    assert samples["control"].first_difference is None
    assert samples["reset"].first_difference.tick == 6
