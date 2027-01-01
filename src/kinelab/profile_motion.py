"""Measure evaluated joints in the approved recording frame."""

from math import dist
from operator import attrgetter

from pydantic import BaseModel, Field, FiniteFloat

from .authority import Event
from .events import MotionProfile
from .layer_coverage import map_pose
from .observed_motion import CoordinateFrame, LengthUnit, Timebase
from .pairing import Digest, Identifier
from .preview import _fingerprint


class _Record(BaseModel, extra="forbid", strict=True, frozen=True, hide_input_in_errors=True):
    pass


class Joint(_Record):
    name: Identifier
    key: Identifier
    group: Identifier
    required: bool = True


class Protection(_Record):
    profile: MotionProfile
    groups: tuple[Identifier, ...] = Field(min_length=1)


class MotionPlan(_Record):
    count: int = Field(gt=0)
    hz: int = Field(gt=0)
    lead_in: int = Field(ge=0)
    joints: tuple[Joint, ...] = Field(min_length=1)
    intervals: tuple[Protection, ...] = Field(min_length=1)

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.model_dump())


class Pose(_Record):
    tick: int
    positions: dict[Identifier, tuple[FiniteFloat, FiniteFloat, FiniteFloat]]


class Evaluation(_Record):
    plan: Digest
    timebase: Timebase
    frame: CoordinateFrame
    poses: tuple[Pose, ...]


class Boundary(_Record):
    interval_id: Identifier
    reason: str
    events: tuple[Event, ...]
    groups: tuple[Identifier, ...]
    before: int | None
    start: int
    end: int
    after: int | None


class Measurement(_Record):
    sample: int
    tick: int
    previous_tick: int | None
    protected_by: tuple[Identifier, ...]
    gap: FiniteFloat | None
    reference_travel: FiniteFloat | None
    draft_travel: FiniteFloat | None


class JointMotion(_Record):
    name: Identifier
    samples: tuple[Measurement, ...]
    measured: int
    max_gap: FiniteFloat | None
    max_reference_travel: FiniteFloat | None
    max_draft_travel: FiniteFloat | None


class MotionComparison(_Record):
    plan: Digest
    unit: LengthUnit
    intervals: tuple[Boundary, ...]
    joints: tuple[JointMotion, ...]


def _boundaries(plan: MotionPlan, ticks: tuple[int, ...]) -> tuple[Boundary, ...]:
    lookup = {tick: index for index, tick in enumerate(ticks)}
    context = attrgetter(
        "project",
        "rig",
        "source_id",
        "recording_id",
        "subject",
        "timebase",
        "frame",
        "revision",
        "controls",
    )
    expected = context(plan.intervals[0].profile)
    groups = {joint.group for joint in plan.joints}
    intervals = {}
    for item in plan.intervals:
        profile = item.profile
        if context(profile) != expected:
            raise ValueError("incompatible_profiles")
        if set(item.groups) - groups:
            raise ValueError("unknown_joint_group")
        rule = profile.rule
        if rule.interval_id in intervals:
            raise ValueError("duplicate_interval")
        start, end = lookup.get(profile.start_tick), lookup.get(profile.end_tick)
        if start is None or end is None:
            raise ValueError("missing_boundary")
        intervals[rule.interval_id] = Boundary(
            interval_id=rule.interval_id,
            reason=profile.reason,
            events=rule.events,
            groups=item.groups,
            before=ticks[start - 1] if start else None,
            start=profile.start_tick,
            end=profile.end_tick,
            after=ticks[end + 1] if end + 1 < len(ticks) else None,
        )
    return tuple(intervals.values())


def _distance(a, b):
    return None if a is None or b is None else dist(a, b)


def _measure(
    joint: Joint, intervals: tuple[Boundary, ...], reference: Evaluation, draft: Evaluation
) -> JointMotion:
    previous_tick = previous_left = previous_right = None
    samples = []
    for index, (ref, alt) in enumerate(zip(reference.poses, draft.poses, strict=True)):
        left, right = ref.positions.get(joint.key), alt.positions.get(joint.key)
        if joint.required and (left is None or right is None):
            raise ValueError("missing_required_joint")
        samples.append(
            Measurement(
                sample=index,
                tick=ref.tick,
                previous_tick=previous_tick,
                protected_by=tuple(
                    b.interval_id
                    for b in intervals
                    if joint.group in b.groups and b.start <= ref.tick <= b.end
                ),
                gap=_distance(left, right),
                reference_travel=_distance(previous_left, left),
                draft_travel=_distance(previous_right, right),
            )
        )
        previous_tick, previous_left, previous_right = ref.tick, left, right

    def peak(values):
        return max((v for v in values if v is not None), default=None)

    return JointMotion(
        name=joint.name,
        samples=tuple(samples),
        measured=sum(s.gap is not None for s in samples),
        max_gap=peak(s.gap for s in samples),
        max_reference_travel=peak(s.reference_travel for s in samples),
        max_draft_travel=peak(s.draft_travel for s in samples),
    )


def compare_motion(
    plan: MotionPlan, reference: Evaluation, draft: Evaluation, *, approved: str
) -> MotionComparison:
    """Supply independently evaluated joint centers in the declared shared coordinates."""
    plan = MotionPlan.model_validate(plan.model_dump())
    reference = Evaluation.model_validate(reference.model_dump())
    draft = Evaluation.model_validate(draft.model_dump())
    if not plan.fingerprint == approved == reference.plan == draft.plan:
        raise ValueError("plan_changed")
    if len({j.name for j in plan.joints}) != len(plan.joints) or len(
        {j.key for j in plan.joints}
    ) != len(plan.joints):
        raise ValueError("duplicate_joint")
    source = plan.intervals[0].profile
    for stream in (reference, draft):
        if stream.timebase != source.timebase:
            raise ValueError("clock_mismatch")
        if stream.frame != source.frame:
            raise ValueError("frame_mismatch")
        if len(stream.poses) != plan.count:
            raise ValueError("incomplete_samples")
    ticks = tuple(pose.tick for pose in reference.poses)
    for index, tick in enumerate(ticks):
        sample = map_pose(
            index, lead_in=plan.lead_in, hz=plan.hz, source=source.timebase, events={}
        )
        if sample.source_tick != tick or draft.poses[index].tick != tick:
            raise ValueError("tick_mismatch")
    intervals = _boundaries(plan, ticks)
    return MotionComparison(
        plan=approved,
        unit=source.frame.length_unit,
        intervals=intervals,
        joints=tuple(_measure(j, intervals, reference, draft) for j in plan.joints),
    )
