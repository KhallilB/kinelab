from runpy import run_path

import pytest

from kinelab.observed_motion import Timebase
from kinelab.profile_motion import (
    Evaluation,
    Joint,
    MotionPlan,
    Pose,
    Protection,
    compare_motion,
)

example = run_path("src/kinelab/test_events.py")["example"]
base = example()[0]
clock = Timebase(numerator=1, denominator=30)
frame = base.frame.model_copy(update={"length_unit": "cm"})


def protect(name, start, end, *, rig="arm", events=("reach",)):
    rule = base.rule.model_copy(
        update={
            "interval_id": name,
            "events": tuple(
                base.rule.events[0].model_copy(update={"event_id": event, "tick": start})
                for event in events
            ),
        }
    )
    profile = base.model_copy(
        update={
            "rig": rig,
            "timebase": clock,
            "frame": frame,
            "start_tick": start,
            "end_tick": end,
            "reason": name,
            "rule": rule,
            "anchors": tuple(
                base.anchors[0].model_copy(update={"event_id": event}) for event in events
            ),
        }
    )
    return Protection(profile=profile, groups=("grip",))


def plan(count, *intervals, key="claw"):
    return MotionPlan(
        count=count,
        hz=30,
        lead_in=10,
        joints=(
            Joint(name="hand", key=key, group="grip"),
            Joint(name="tip", key="end", group="tool", required=False),
        ),
        intervals=intervals,
    )


def evaluate(p, coordinates, *, tip=False):
    return Evaluation(
        plan=p.fingerprint,
        timebase=clock,
        frame=frame,
        poses=tuple(
            Pose(
                tick=tick,
                positions={p.joints[0].key: point, **({"end": (0, 0, 0)} if tip else {})},
            )
            for tick, point in enumerate(coordinates, 10)
        ),
    )


def test_same_pose_on_entry_can_hide_a_large_step():
    p = plan(2, protect("hold", 11, 11))
    ref = evaluate(p, [(0, 0, 0), (3, 0, 0)])
    draft = evaluate(p, [(8, 0, 0), (3, 0, 0)])
    result = compare_motion(p, ref, draft, approved=p.fingerprint)
    hand = result.joints[0]
    assert result.unit == "cm"
    assert [row.gap for row in hand.samples] == [8, 0]
    assert hand.samples[0].reference_travel is None
    step = hand.samples[1]
    assert (step.previous_tick, step.tick) == (10, 11)
    assert (step.reference_travel, step.draft_travel) == (3, 5)
    assert (hand.max_gap, hand.max_reference_travel, hand.max_draft_travel) == (8, 3, 5)
    assert hand.measured == 2
    omitted = result.joints[1]
    assert omitted.name == "tip" and omitted.measured == 0 and omitted.max_gap is None


def test_all_boundaries_keep_reasons_and_simultaneous_events():
    p = plan(
        7,
        protect("first", 11, 12, events=("reach", "lift")),
        protect("second", 14, 14),
        protect("last", 16, 16),
    )
    ref = evaluate(p, [(0, 0, 0)] * 7)
    result = compare_motion(p, ref, ref, approved=p.fingerprint)
    a, b, c = result.intervals
    assert [(x.before, x.start, x.end, x.after) for x in (a, b, c)] == [
        (10, 11, 12, 13),
        (13, 14, 14, 15),
        (15, 16, 16, None),
    ]
    assert a.reason == "first"
    assert [(e.event_id, e.tick) for e in a.events] == [("reach", 11), ("lift", 11)]
    assert [s.protected_by for s in result.joints[0].samples] == [
        (),
        ("first",),
        ("first",),
        (),
        ("second",),
        (),
        ("last",),
    ]


@pytest.mark.parametrize("rig,key", [("arm", "claw"), ("figure", "palm")])
def test_protected_gap_ignores_larger_unrestricted_change(rig, key):
    p = plan(3, protect("grasp", 10, 11, rig=rig), key=key)
    ref = evaluate(p, [(0, 0, 0)] * 3, tip=True)
    draft = evaluate(p, [(0, 0, 0), (0, 3, 4), (0, 0, 0)], tip=True)
    draft.poses[1].positions["end"] = (12, 0, 0)
    result = compare_motion(p, ref, draft, approved=p.fingerprint)
    assert result.intervals[0].before is None
    assert result.joints[1].max_gap == 12
    assert [
        (j.name, s.tick, s.gap, result.unit)
        for j in result.joints
        for s in j.samples
        if s.protected_by and s.gap
    ] == [("hand", 11, 5, "cm")]


@pytest.mark.parametrize(
    "change,code",
    [
        ("clock", "clock_mismatch"),
        ("missing", "missing_required_joint"),
        ("truncated", "incomplete_samples"),
        ("shifted", "tick_mismatch"),
        ("axes", "frame_mismatch"),
        ("other", "plan_changed"),
        ("bounds", "missing_boundary"),
    ],
)
def test_incompatible_evidence_withholds_measurements(change, code):
    p = plan(2, protect("hold", 11, 12 if change == "bounds" else 11))
    ref = evaluate(p, [(0, 0, 0)] * 2)
    draft = ref.model_copy(deep=True)
    if change == "clock":
        draft = draft.model_copy(update={"timebase": base.timebase})
    if change == "missing":
        draft.poses[1].positions.clear()
    if change == "truncated":
        ref = draft = draft.model_copy(update={"poses": draft.poses[:1]})
    if change == "shifted":
        draft = draft.model_copy(update={"poses": draft.poses[::-1]})
    if change == "axes":
        draft = draft.model_copy(update={"frame": base.frame})
    if change == "other":
        p = plan(2, protect("hold", 11, 11, rig="other"))
    with pytest.raises(ValueError, match=code):
        compare_motion(p, ref, draft, approved=p.fingerprint)


def test_partial_joint_does_not_bridge_gap_or_hide_the_other_stream():
    p = plan(3, protect("grasp", 11, 11))
    ref = evaluate(p, [(0, 0, 0)] * 3, tip=True)
    draft = ref.model_copy(deep=True)
    del draft.poses[1].positions["end"]
    draft.poses[2].positions["end"] = (0, 0, 4)
    tip = compare_motion(p, ref, draft, approved=p.fingerprint).joints[1]
    assert tip.measured == 2 and tip.max_gap == 4
    assert tip.samples[1].gap is None
    assert tip.max_draft_travel is None and tip.max_reference_travel == 0


@pytest.mark.parametrize(
    "change,code",
    [
        ("stale", "plan_changed"),
        ("rig", "incompatible_profiles"),
        ("alias", "duplicate_joint"),
        ("unknown", "unknown_joint_group"),
        ("duplicate", "duplicate_interval"),
    ],
)
def test_ambiguous_protection_does_not_show_a_zero_gap(change, code):
    first = protect("hold", 10, 10)
    second = protect("release", 11, 11, rig="other" if change == "rig" else "arm")
    if change == "unknown":
        first = first.model_copy(update={"groups": ("absent",)})
    p = plan(
        2,
        first,
        first if change == "duplicate" else second,
        key="end" if change == "alias" else "claw",
    )
    ref = evaluate(p, [(0, 0, 0)] * 2)
    with pytest.raises(ValueError, match=code):
        compare_motion(p, ref, ref, approved="a" * 64 if change == "stale" else p.fingerprint)
