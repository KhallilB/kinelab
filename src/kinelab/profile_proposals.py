"""Rank single-control changes against a host-approved character and cohort."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from math import fsum
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal

from pydantic import BaseModel, Field, FiniteFloat

from .character_cohort import (
    Appearance,
    CharacterComparison,
    Clip,
    CohortPlan,
    compare_character,
)
from .events import resolve_settings
from .observed_motion import LengthUnit
from .pairing import Digest, Identifier
from .preview import _fingerprint
from .profile_motion import MotionPlan
from .publication import PublicationError, _publish

type Goal = Literal["less_travel", "more_travel"]


@dataclass(frozen=True)
class ProposalContext:
    plan: CohortPlan
    original: Appearance
    parent: Appearance
    settings: dict[str, float]
    parent_revision: str
    grant: str
    evaluate: Callable[[MotionPlan, dict[str, float]], Clip]


class _Record(BaseModel, extra="forbid", strict=True, frozen=True, hide_input_in_errors=True):
    pass


class ProposalRequest(_Record):
    version: Literal["profile-proposals-v1"] = "profile-proposals-v1"
    request_id: Identifier
    goal: Goal
    project: Identifier
    subject: Identifier
    windows: tuple[Identifier, ...]
    plan: Digest
    original: Digest
    parent: Digest
    parent_revision: Identifier
    grant: Identifier
    settings: dict[Identifier, FiniteFloat]
    limits: dict[Identifier, tuple[FiniteFloat, FiniteFloat]]
    method: Literal["total_boundary_travel"] = "total_boundary_travel"
    tie_rule: Literal["control_then_value"] = "control_then_value"
    max_candidates: int = Field(ge=1, le=32)
    max_evaluations: int = Field(ge=1, le=256)


class Candidate(_Record):
    ref: Digest
    control: Identifier
    value: FiniteFloat
    settings: dict[Identifier, FiniteFloat]
    travel: FiniteFloat
    reason: str
    evidence: CharacterComparison


class ProposalReply(_Record):
    status: Literal["ranked", "incomplete"]
    request: ProposalRequest
    parent: CharacterComparison
    candidates: tuple[Candidate, ...]
    evaluations: int
    unit: LengthUnit
    unknowns: tuple[str, ...] = ("contact", "recognizability", "perceived_quality")


def request_proposals(
    context: ProposalContext,
    request_id: str,
    goal: Goal,
    *,
    max_candidates: int = 8,
    max_evaluations: int = 64,
) -> ProposalRequest:
    first = context.plan.motions[0].intervals[0].profile
    limits = {c.source: (c.minimum, c.maximum) for c in first.controls}
    if not limits or context.settings.keys() != limits.keys():
        raise ValueError("invalid_settings")
    for motion in context.plan.motions:
        profile = motion.intervals[0].profile
        if profile.controls != first.controls:
            raise ValueError("incompatible_controls")
        resolve_settings(profile, profile.start_tick, context.settings)
    return ProposalRequest(
        request_id=request_id,
        goal=goal,
        project=first.project,
        subject=first.subject,
        windows=tuple(sorted(context.plan.coverage.windows)),
        plan=context.plan.fingerprint,
        original=context.original.appearance,
        parent=context.parent.appearance,
        parent_revision=context.parent_revision,
        grant=context.grant,
        settings=context.settings,
        limits=limits,
        max_candidates=max_candidates,
        max_evaluations=max_evaluations,
    )


def _current(context: ProposalContext, request: ProposalRequest) -> None:
    approved = request_proposals(
        context,
        request.request_id,
        request.goal,
        max_candidates=request.max_candidates,
        max_evaluations=request.max_evaluations,
    )
    if approved != request:
        raise ValueError("stale_request")


def _measure(context, draft, request):
    result = compare_character(context.plan, context.original, draft, approved=request.plan)
    sides = {
        (row.citation.recording_id, row.citation.interval_id, row.citation.side)
        for row in result.transitions
    }
    _, originals = context.original.inventory(context.plan.coverage)
    _, clips = draft.inventory(context.plan.coverage)
    for motion in context.plan.motions:
        for interval in motion.intervals:
            source = interval.profile
            key = source.recording_id, source.rule.interval_id
            if any((*key, side) not in sides for side in ("entry", "exit")):
                return result, None
            left = originals[source.recording_id].select(source)
            right = clips[source.recording_id].select(source)
            joints = [j.key for j in motion.joints if j.group in interval.groups]
            for a, b in zip(left.poses, right.poses, strict=True):
                if source.start_tick <= a.tick <= source.end_tick and any(
                    a.positions.get(j) != b.positions.get(j) for j in joints
                ):
                    raise ValueError("protected_joint_changed")
    return result, fsum(row.draft for row in result.transitions)


def _reason(travel, baseline, unit):
    total = f"Total travel is {travel:g} {unit}"
    if travel == baseline:
        return f"{total}, the same as the parent."
    direction = "less" if travel < baseline else "more"
    return f"{total}, {abs(travel - baseline):g} {unit} {direction} than the parent."


def propose(context: ProposalContext, request: ProposalRequest) -> ProposalReply:
    _current(context, request)
    choices = sorted(
        (name, value)
        for name, bounds in request.limits.items()
        for value in bounds
        if value != request.settings[name]
    )
    cost = len(choices) * len(context.plan.motions)
    if len(choices) > request.max_candidates or cost > request.max_evaluations:
        raise ValueError("budget_exceeded")
    parent, baseline = _measure(context, context.parent, request)
    unit = context.plan.motions[0].intervals[0].profile.frame.length_unit
    candidates = []
    evaluations = 0
    if baseline is not None:
        for control, value in choices:
            settings = {**request.settings, control: value}
            clips = tuple(context.evaluate(m, settings.copy()) for m in context.plan.motions)
            evaluations += len(clips)
            digest = _fingerprint((request.parent, settings, [c.model_dump() for c in clips]))
            draft = context.parent.model_copy(
                update={"appearance": digest, "parent": request.parent, "clips": clips}
            )
            evidence, travel = _measure(context, draft, request)
            if travel is None:
                candidates.clear()
                break
            candidates.append(
                Candidate(
                    ref=_fingerprint((request.model_dump(), digest)),
                    control=control,
                    value=value,
                    settings=settings,
                    travel=travel,
                    reason=_reason(travel, baseline, unit),
                    evidence=evidence,
                )
            )
    candidates.sort(key=lambda c: c.travel, reverse=request.goal == "more_travel")
    return ProposalReply(
        status="ranked" if candidates else "incomplete",
        request=request,
        parent=parent,
        candidates=tuple(candidates),
        evaluations=evaluations,
        unit=unit,
    )


def verify_reply(
    context: ProposalContext, request: ProposalRequest, reply: dict
) -> ProposalReply:
    expected = propose(context, request)
    if json.dumps(reply, sort_keys=True, allow_nan=False) != json.dumps(
        expected.model_dump(mode="json"), sort_keys=True
    ):
        raise ValueError("invalid_reply")
    return expected


def save_preview(
    root: Path,
    current: Callable[[], ProposalContext],
    request: ProposalRequest,
    reply: dict,
) -> str:
    """Save one verified preview per host request in a stable, trusted local store."""
    host = current()
    _current(host, request)
    path = root / (_fingerprint((request.project, request.request_id)) + ".json")
    payload = json.dumps(reply, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()

    def received():
        try:
            if not S_ISDIR(root.lstat().st_mode):
                raise ValueError("preview_unavailable")
            info = path.lstat()
        except FileNotFoundError:
            return False
        if (
            not S_ISREG(info.st_mode)
            or info.st_size != len(payload)
            or path.read_bytes() != payload
        ):
            raise ValueError("preview_conflict")
        return True

    snapshot = json.loads(payload)
    if not isinstance(snapshot, dict) or _fingerprint(snapshot.get("request")) != _fingerprint(
        request.model_dump(mode="json")
    ):
        raise ValueError("invalid_reply")
    if not received():
        if verify_reply(host, request, snapshot).status != "ranked":
            raise ValueError("incomplete")
        _current(current(), request)
        try:
            _publish(path, payload, conflict="preview_conflict")
        except PublicationError as error:
            if str(error) != "preview_conflict" or not received():
                raise
    _current(current(), request)
    return _fingerprint(snapshot)
