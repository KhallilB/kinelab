"""Preview project-defined motion anchors without changing a recording."""

from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .authority import AuthorityPolicy, IntervalRule, Trace, check_authority
from .observed_motion import CoordinateFrame, MotionObservation, Timebase, normalize_observation
from .pairing import Coverage, Identifier
from .preview import _fingerprint

_PROTECTED = {"root_path", "event_time", "tick", "path"}
type Effect = Literal["posture", "color", "silhouette"]


class _Record(BaseModel, extra="forbid", strict=True, frozen=True, hide_input_in_errors=True):
    pass


class Anchor(_Record):
    event_id: Identifier
    kind: Identifier
    role: Identifier
    object_id: Identifier
    position: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    tolerance: FiniteFloat = Field(ge=0)


class Control(_Record):
    source: Identifier
    effects: tuple[Effect, ...] = Field(min_length=1)
    warning: str | None = None
    minimum: FiniteFloat = 0.0
    maximum: FiniteFloat = 1.0

    @model_validator(mode="after")
    def check_mapping(self) -> Self:
        if self.source in _PROTECTED:
            raise ValueError("protected_setting")
        if self.minimum >= self.maximum:
            raise ValueError("invalid_setting_range")
        if len(set(self.effects)) != len(self.effects):
            raise ValueError("duplicate_effect")
        if len(self.effects) > 1 and not (self.warning or "").strip():
            raise ValueError("coupling_warning_required")
        return self


class MotionProfile(_Record):
    version: Literal["motion-profile-v1"]
    project: Identifier
    revision: Identifier
    rig: Identifier
    source_id: Identifier
    recording_id: Identifier
    subject: Identifier
    source_kind: Identifier
    timebase: Timebase
    frame: CoordinateFrame
    rule: IntervalRule
    anchors: tuple[Anchor, ...]
    start_tick: int
    end_tick: int
    reason: str
    controls: tuple[Control, ...]

    @model_validator(mode="after")
    def fixed_interval(self) -> Self:
        ids = {event.event_id for event in self.rule.events}
        if (
            len(ids) != len(self.rule.events)
            or len(ids) != len(self.anchors)
            or ids != {a.event_id for a in self.anchors}
        ):
            raise ValueError("anchor_mismatch")
        if not self.reason.strip() or any(
            not self.start_tick <= e.tick <= self.end_tick for e in self.rule.events
        ):
            raise ValueError("invalid_protected_interval")
        if len({c.source for c in self.controls}) != len(self.controls):
            raise ValueError("duplicate_control")
        return self

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.model_dump())


class Setting(_Record):
    source: Identifier
    effect: Effect
    value: FiniteFloat


class Preview(_Record):
    observation: MotionObservation
    active: tuple[Setting, ...]
    held: tuple[Setting, ...]
    reason: str | None
    warnings: tuple[str, ...]


def preview_profile(
    profile: MotionProfile,
    source: MotionObservation,
    coverage: Coverage,
    trace: Trace,
    *,
    approved: str,
    tick: int,
    settings: dict[str, float],
) -> Preview:
    """Use the profile clock for the selection and the frame's unit for all anchors."""
    profile = MotionProfile.model_validate(profile.model_dump())
    if profile.fingerprint != approved:
        raise ValueError("profile_changed")
    metadata = source.metadata
    if metadata.source_id != profile.source_id or metadata.recording_id != profile.recording_id:
        raise ValueError("recording_mismatch")
    if metadata.action.actor_id != profile.subject:
        raise ValueError("subject_mismatch")
    if metadata.action.kind != profile.source_kind:
        raise ValueError("action_mismatch")
    if metadata.coordinate_frame != profile.frame:
        raise ValueError("frame_mismatch")
    if metadata.interval_id != profile.rule.interval_id:
        raise ValueError("interval_mismatch")
    observation = normalize_observation(source, coverage, profile.timebase)
    if type(tick) is not int:
        raise ValueError("invalid_tick")
    if not observation.start_tick <= tick <= observation.end_tick:
        raise ValueError("tick_outside_observation")
    if profile.start_tick < observation.start_tick or profile.end_tick > observation.end_tick:
        raise ValueError("incomplete_protected_interval")
    if {e.event_id: e.tick for e in observation.events} != {
        e.event_id: e.tick for e in profile.rule.events
    }:
        raise ValueError("event_mismatch")
    policy = AuthorityPolicy(
        project=profile.project, timebase=profile.timebase, intervals=(profile.rule,)
    )
    result = check_authority(policy, trace)
    if result.status != "verified":
        raise ValueError(result.status)

    return Preview(observation=observation, **resolve_settings(profile, tick, settings))


def resolve_settings(profile: MotionProfile, tick: int, settings: dict[str, float]) -> dict:
    """Resolve effects only. The caller verifies the source and timing."""
    if _PROTECTED.intersection(settings):
        raise ValueError("protected_setting")
    if settings.keys() - {control.source for control in profile.controls}:
        raise ValueError("undeclared_setting")
    protected = profile.start_tick <= tick <= profile.end_tick
    held = []
    active = []
    warnings = []
    for control in profile.controls:
        if control.source not in settings:
            continue
        value = settings[control.source]
        if type(value) not in (float, int) or not control.minimum <= value <= control.maximum:
            raise ValueError("setting_out_of_range")
        if control.warning:
            warnings.append(control.warning)
        for effect in control.effects:
            setting = Setting(source=control.source, effect=effect, value=value)
            if protected and effect == "posture":
                held.append(setting)
            else:
                active.append(setting)
    return {
        "active": tuple(active),
        "held": tuple(held),
        "reason": profile.reason if protected else None,
        "warnings": tuple(warnings),
    }
