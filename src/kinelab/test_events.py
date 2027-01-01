from runpy import run_path

import pytest
from pydantic import ValidationError

from kinelab.authority import Event, IntervalRule, IntervalTrace, Trace
from kinelab.events import Anchor, Control, MotionProfile, preview_profile
from kinelab.observed_motion import MotionObservation, Timebase

observations = run_path("src/kinelab/test_observed_motion.py")
COVERAGE = observations["COVERAGE"]
ROBOT = observations["ROBOT"]
STOP = observations["STOP"]

HANDOFF = {
    **STOP,
    "metadata": {
        **STOP["metadata"],
        "action": {"kind": "transfer", "actor_id": "courier"},
        "recording_id": "delivery-demo",
    },
    "events": ({"event_id": "release", "tick": 33},),
}


def example(raw=ROBOT):
    robot = raw is ROBOT
    source = MotionObservation.model_validate(raw)
    metadata = source.metadata
    event = Event(
        event_id=source.events[0].event_id,
        tick=330 if robot else 33033,
        owner=metadata.action.actor_id,
        side="claw" if robot else "left",
        path=("origin", "target"),
    )
    rule = IntervalRule(interval_id=metadata.interval_id, events=(event,), limits=())
    anchor = Anchor(
        event_id=event.event_id,
        kind="reach" if robot else "handoff",
        role="picker" if robot else "courier",
        object_id="part" if robot else "parcel",
        position=(1, 2, 3),
        tolerance=0.1,
    )
    profile = MotionProfile(
        version="motion-profile-v1",
        project="assembly" if robot else "delivery",
        revision="v1",
        rig="arm" if robot else "figure",
        source_id=metadata.source_id,
        recording_id=metadata.recording_id,
        subject=metadata.action.actor_id,
        source_kind=metadata.action.kind,
        timebase=Timebase(numerator=1, denominator=30000),
        frame=metadata.coordinate_frame,
        rule=rule,
        anchors=(anchor,),
        start_tick=event.tick - 1,
        end_tick=event.tick + 1,
        reason="contact",
        controls=(
            Control(
                source="style",
                effects=("posture", "color"),
                warning="Posture and color change together.",
            ),
            Control(source="width", effects=("silhouette",)),
        ),
    )
    trace = Trace(
        project=profile.project,
        timebase=profile.timebase,
        intervals=(IntervalTrace(interval_id=rule.interval_id, events=(event,), series=()),),
    )
    return profile, source, trace


@pytest.mark.parametrize(
    "raw,kind,unit,tick", [(ROBOT, "reach", "mm", 330), (HANDOFF, "handoff", "m", 33033)]
)
def test_project_definitions_round_trip_and_match_exact_event_time(raw, kind, unit, tick):
    profile, source, trace = example(raw)
    restored = MotionProfile.model_validate_json(profile.model_dump_json())
    assert restored == profile
    result = preview_profile(
        restored, source, COVERAGE, trace, approved=profile.fingerprint, tick=tick, settings={}
    )
    assert result.observation.events[0].tick == tick
    assert result.observation.metadata.coordinate_frame.length_unit == unit
    assert restored.anchors[0].kind == kind


@pytest.mark.parametrize(
    "name,code",
    [
        ("root_path", "protected_setting"),
        ("event_time", "protected_setting"),
        ("glow", "undeclared_setting"),
    ],
)
def test_no_profile_override_of_motion_or_unknown_knobs(name, code):
    profile, source, trace = example()
    with pytest.raises(ValueError, match=code):
        preview_profile(
            profile,
            source,
            COVERAGE,
            trace,
            approved=profile.fingerprint,
            tick=330,
            settings={name: 0.5},
        )


def test_coupling_requires_warning_and_holds_only_posture_during_contact():
    with pytest.raises(ValidationError, match="coupling_warning_required"):
        Control(source="style", effects=("posture", "color"))
    profile, source, trace = example()
    for tick in (328, 329, 330, 331, 332):
        result = preview_profile(
            profile,
            source,
            COVERAGE,
            trace,
            approved=profile.fingerprint,
            tick=tick,
            settings={"style": 0.7, "width": 0.5},
        )
        assert result.warnings == ("Posture and color change together.",)
        active = {setting.effect: setting.value for setting in result.active}
        assert active["color"] == 0.7 and active["silhouette"] == 0.5
        if 329 <= tick <= 331:
            assert "posture" not in active
            assert result.held[0].effect == "posture"
            assert result.reason == "contact"
        else:
            assert active["posture"] == 0.7
            assert not result.held


@pytest.mark.parametrize(
    "change,code",
    [
        ("tick", "event_mismatch"),
        ("path", "event_mismatch"),
        ("subject", "subject_mismatch"),
        ("units", "frame_mismatch"),
        ("revision", "profile_changed"),
        ("bounds", "setting_out_of_range"),
        ("fraction", "invalid_tick"),
        ("late", "tick_outside_observation"),
    ],
)
def test_changed_evidence_or_selection_refuses_preview(change, code):
    profile, source, trace = example()
    approved = profile.fingerprint
    if change == "tick":
        source = source.model_copy(
            update={"events": (source.events[0].model_copy(update={"tick": 10}),)}
        )
    elif change == "path":
        item = trace.intervals[0]
        event = item.events[0].model_copy(update={"path": ("elsewhere",)})
        trace = trace.model_copy(
            update={"intervals": (item.model_copy(update={"events": (event,)}),)}
        )
    elif change == "subject":
        action = source.metadata.action.model_copy(update={"actor_id": "other"})
        source = source.model_copy(
            update={"metadata": source.metadata.model_copy(update={"action": action})}
        )
    elif change == "units":
        frame = source.metadata.coordinate_frame.model_copy(update={"length_unit": "cm"})
        source = source.model_copy(
            update={"metadata": source.metadata.model_copy(update={"coordinate_frame": frame})}
        )
    elif change == "revision":
        profile = profile.model_copy(update={"revision": "v2"})
    with pytest.raises(ValueError, match=code):
        preview_profile(
            profile,
            source,
            COVERAGE,
            trace,
            approved=approved,
            tick={"fraction": 330.5, "late": 361}.get(change, 330),
            settings={"width": 2} if change == "bounds" else {},
        )


@pytest.mark.parametrize("key", ["root_path", "event_time"])
def test_protected_fields_are_not_declarable_styles(key):
    with pytest.raises(ValidationError, match="protected_setting"):
        Control(source=key, effects=("color",))
    with pytest.raises(ValidationError):
        Control(source="style", effects=(key,))


@pytest.mark.parametrize("field", ["source_id", "recording_id"])
def test_profile_cannot_cross_recordings_with_matching_ticks(field):
    profile, source, trace = example()
    metadata = source.metadata.model_copy(update={field: "different"})
    with pytest.raises(ValueError, match="recording_mismatch"):
        preview_profile(
            profile,
            source.model_copy(update={"metadata": metadata}),
            COVERAGE,
            trace,
            approved=profile.fingerprint,
            tick=330,
            settings={},
        )


@pytest.mark.parametrize("raw", [ROBOT, HANDOFF])
def test_changed_source_action_invalidates_approved_mapping(raw):
    profile, source, trace = example(raw)
    changed = source.model_dump()
    changed["metadata"]["action"]["kind"] = "walk"
    observation = MotionObservation.model_validate(changed)
    with pytest.raises(ValueError, match="action_mismatch"):
        preview_profile(
            profile,
            observation,
            COVERAGE,
            trace,
            approved=profile.fingerprint,
            tick=profile.rule.events[0].tick,
            settings={},
        )
