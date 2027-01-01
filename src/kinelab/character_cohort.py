"""Compare one character's entry and exit travel across required recordings."""

from typing import Literal

from pydantic import BaseModel, Field, FiniteFloat

from .events import MotionProfile
from .observed_motion import LengthUnit
from .pairing import Comparison, Coverage, Digest, Identifier, compare
from .preview import _fingerprint
from .profile_motion import Evaluation, MotionComparison, MotionPlan, compare_motion


class _Record(BaseModel, extra="forbid", strict=True, frozen=True, hide_input_in_errors=True):
    pass


class CohortPlan(_Record):
    coverage: Coverage
    original: Digest
    motions: tuple[MotionPlan, ...] = Field(min_length=1)

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.model_dump())


class Actor(_Record):
    character: Identifier
    rig: Identifier
    evaluation: Evaluation


class Clip(_Record):
    source_id: Identifier
    recording_id: Identifier
    lineup: tuple[Actor, ...]

    def select(self, source: MotionProfile) -> Evaluation:
        if self.source_id != source.source_id:
            raise ValueError("source_mismatch")
        actors = {actor.character: actor for actor in self.lineup}
        if len(actors) != len(self.lineup):
            raise ValueError("duplicate_character")
        actor = actors.get(source.subject)
        if actor is None:
            raise ValueError("absent_character")
        if actor.rig != source.rig:
            raise ValueError("rig_mismatch")
        return actor.evaluation


class Appearance(_Record):
    appearance: Digest
    parent: Digest | None = None
    split: Identifier
    dataset_sha256: Digest
    evaluator_sha256: Digest
    clips: tuple[Clip, ...]

    def inventory(self, plan: Coverage) -> tuple[Coverage, dict[str, Clip]]:
        clips = {clip.recording_id: clip for clip in self.clips}
        if len(clips) != len(self.clips):
            raise ValueError("duplicate_recording")
        # Actual inventories may be empty even though a plan must have windows.
        actual = plan.model_copy(
            update={
                "split": self.split,
                "dataset_sha256": self.dataset_sha256,
                "evaluator_sha256": self.evaluator_sha256,
                "windows": frozenset(clips),
            }
        )
        return actual, clips


class Citation(_Record):
    measurement: Digest
    plan: Digest
    draft: Digest
    source_id: Identifier
    recording_id: Identifier
    point: Identifier
    interval_id: Identifier
    side: Literal["entry", "exit"]
    samples: tuple[int, int]
    ticks: tuple[int, int]


class Transition(_Record):
    citation: Citation
    original: FiniteFloat
    draft: FiniteFloat
    unit: LengthUnit

    @property
    def difference(self) -> float:
        return abs(self.original - self.draft)

    @property
    def moved_less(self) -> str:
        if self.original == self.draft:
            return "equal"
        return "original" if self.original < self.draft else "draft"


class CharacterComparison(_Record):
    character: Identifier
    original: Digest
    parent: Digest | None
    draft: Digest
    coverage: Comparison
    status: Literal["incomplete", "measured", "not_applicable"]
    transitions: tuple[Transition, ...]

    @property
    def worst(self) -> Transition | None:
        return max(self.transitions, key=lambda row: row.difference, default=None)

    def reopen(self, citation: Citation) -> Transition:
        for row in self.transitions:
            if row.citation == citation:
                return row
        raise ValueError("unknown_transition")


def _transitions(
    plan: MotionPlan, motion: MotionComparison, approved: str, draft: str
) -> tuple[Transition, ...] | None:
    source = plan.intervals[0].profile
    measurement = _fingerprint(motion.model_dump())
    index = {s.tick: s.sample for s in motion.joints[0].samples}
    rows = []
    for boundary in motion.intervals:
        for joint, measured in zip(plan.joints, motion.joints, strict=True):
            if joint.group not in boundary.groups:
                continue
            for side, previous, tick in (
                ("entry", boundary.before, boundary.start),
                ("exit", boundary.end, boundary.after),
            ):
                if previous is None or tick is None:
                    continue
                step = measured.samples[index[tick]]
                if step.reference_travel is None or step.draft_travel is None:
                    return None
                citation = Citation(
                    measurement=measurement,
                    plan=approved,
                    draft=draft,
                    source_id=source.source_id,
                    recording_id=source.recording_id,
                    point=joint.name,
                    interval_id=boundary.interval_id,
                    side=side,
                    samples=(step.sample - 1, step.sample),
                    ticks=(previous, tick),
                )
                rows.append(
                    Transition(
                        citation=citation,
                        original=step.reference_travel,
                        draft=step.draft_travel,
                        unit=motion.unit,
                    )
                )
    return tuple(rows)


def _checked_source(first_motion: MotionPlan, motion: MotionPlan) -> MotionProfile:
    first = first_motion.intervals[0].profile
    source = motion.intervals[0].profile
    if source.project != first.project or source.subject != first.subject:
        raise ValueError("character_mismatch")
    if source.rig != first.rig:
        raise ValueError("rig_mismatch")
    if source.timebase != first.timebase or motion.hz != first_motion.hz:
        raise ValueError("clock_mismatch")
    if source.frame != first.frame:
        raise ValueError("frame_mismatch")
    if motion.joints != first_motion.joints:
        raise ValueError("joint_mismatch")
    return source


def compare_character(
    plan: CohortPlan, original: Appearance, draft: Appearance, *, approved: str
) -> CharacterComparison:
    """Supply independently verified appearance digests and evaluated lineups."""
    if plan.fingerprint != approved:
        raise ValueError("plan_changed")
    if original.appearance != plan.original:
        raise ValueError("original_changed")
    first = plan.motions[0].intervals[0].profile
    ids = [p.intervals[0].profile.recording_id for p in plan.motions]
    if len(ids) != len(plan.coverage.windows) or set(ids) != plan.coverage.windows:
        raise ValueError("recording_plan_mismatch")
    left, originals = original.inventory(plan.coverage)
    right, drafts = draft.inventory(plan.coverage)
    coverage = compare(plan.coverage, left, right)
    incomplete = CharacterComparison(
        character=first.subject,
        original=plan.original,
        draft=draft.appearance,
        parent=draft.parent,
        coverage=coverage,
        status="incomplete",
        transitions=(),
    )
    if coverage.status != "matched":
        return incomplete
    rows = []
    for motion in plan.motions:
        source = _checked_source(plan.motions[0], motion)
        reference = originals[source.recording_id].select(source)
        candidate = drafts[source.recording_id].select(source)
        try:
            measured = compare_motion(motion, reference, candidate, approved=motion.fingerprint)
        except ValueError as exc:
            if str(exc) in {"incomplete_samples", "missing_required_joint"}:
                return incomplete
            raise
        transitions = _transitions(motion, measured, approved, draft.appearance)
        if transitions is None:
            return incomplete
        rows.extend(transitions)
    return incomplete.model_copy(
        update={
            "status": "measured" if rows else "not_applicable",
            "transitions": tuple(rows),
        }
    )
