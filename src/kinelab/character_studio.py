"""Evaluate a local character draft against a current review citation."""

import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction

from .events import resolve_settings
from .inspection_pack import Comparison
from .profile_motion import Evaluation, MotionPlan, Pose, compare_motion
from .receipt import _reject_duplicate_fields
from .replay_view import replay


@dataclass(frozen=True)
class CharacterProject:
    """Trusted host mapping for one recording, rig and protected interval."""

    pack: Comparison
    plan: MotionPlan
    evaluation_revision: str
    evaluate: Callable


def _restore(saved, pin, defaults, initial):
    if saved is None:
        return defaults.copy(), initial
    if not isinstance(saved, str) or len(saved) > 8192:
        raise ValueError
    data = json.loads(saved, object_pairs_hook=_reject_duplicate_fields)
    settings = data.pop("settings")
    when = data.pop("seconds")
    if (
        data != pin
        or not isinstance(settings, dict)
        or settings.keys() != defaults.keys()
        or not isinstance(when, str)
        or len(when) > 64
        or not re.fullmatch(r"[0-9]+(/[1-9][0-9]*)?", when)
    ):
        raise ValueError
    seconds = Fraction(when)
    if str(seconds) != when:
        raise ValueError
    return settings, seconds


def _edit(saved, pin, defaults, times, change, seconds, step, reset):
    try:
        settings, when = _restore(saved, pin, defaults, times[1])
        if not times[0] <= when <= times[-1] or type(step) is not int or step not in (-1, 0, 1):
            raise ValueError
        if seconds is not None:
            if step or not isinstance(seconds, Fraction):
                raise ValueError
            if not times[0] <= seconds <= times[-1] or len(str(seconds)) > 64:
                raise ValueError
            when = seconds
        elif step:
            when = next(t for t in times[::step] if (t - when) * step > 0)
        if any(type(v) is not int or v not in (0, 1) for v in settings.values()):
            raise ValueError
        if type(reset) is not bool or (reset and change is not None):
            raise ValueError
        if reset:
            settings = defaults
        elif change is not None:
            key, value = change
            if key not in defaults or type(value) is not int or value not in (0, 1):
                raise ValueError
            settings[key] = value
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError, StopIteration):
        raise ValueError("invalid_draft") from None
    return settings, when


def _selection(rows, times, when):
    left = max(r["sample"] for r, t in zip(rows, times, strict=True) if t <= when)
    right = min(r["sample"] for r, t in zip(rows, times, strict=True) if t >= when)
    return {
        "seconds": str(when),
        "sample": left if left == right else None,
        "bracket": [left, right],
    }


def _text(motion, frames, selected, settings, pin):
    window = pin["window"]
    peak = max(motion.joints, key=lambda j: j.max_gap)
    unit = motion.unit
    measured = sum(j.measured == len(frames) for j in motion.joints)
    sample = selected["sample"]
    where = (
        f"Sample {sample}"
        if sample is not None
        else f"Between samples {selected['bracket']} · no measurement"
    )
    lines = [
        f"{window['recording_id']} · {window['revision']} · {pin['subject']} · {pin['profile_revision']}",
        f"{where} at {selected['seconds']} s",
        " · ".join(f"{k} {v}" for k, v in settings.items()),
        "Synthetic joint centers. Only the body and ball positions are recorded.",
        f"{measured}/{len(motion.joints)} joints at all {len(frames)} samples.",
        f"Largest gap · {peak.name} {peak.max_gap:.4g} {unit}",
    ]
    for index, (frame, point) in enumerate(zip(frames, peak.samples, strict=True)):
        if frame["reason"]:
            lines.append(frame["reason"])
        if index:
            lines.append(
                f"{frames[index - 1]['sample']} → {frame['sample']} travel · "
                f"original {point.reference_travel:.4g} {unit} · "
                f"draft {point.draft_travel:.4g} {unit}"
            )
        lines.append(
            f"Sample {frame['sample']} · {frame['seconds']} s · {peak.name} gap {point.gap:.4g} {unit}"
        )
    lines.append("Contact, recognizability and perceived quality remain unchecked.")
    return "\n".join(lines)


def pose_stream(plan, samples):
    profile = plan.intervals[0].profile
    return Evaluation(
        plan=plan.fingerprint,
        timebase=profile.timebase,
        frame=profile.frame,
        poses=tuple(
            Pose(
                tick=tick,
                positions=dict(zip((j.key for j in plan.joints), points, strict=True)),
            )
            for tick, points in samples
        ),
    )


def inspect_draft(
    connection,
    pending,
    turn,
    citation,
    project: CharacterProject,
    *,
    saved: str | None = None,
    change: tuple[str, int] | None = None,
    seconds: Fraction | None = None,
    step: int = 0,
    reset: bool = False,
    include_samples: bool = False,
) -> dict:
    """Return a fresh snapshot. Keep the prior local file on any failure."""
    provider = pending.grant_revision
    grant = pending.revision()
    source = pending.inspection
    report = replay(connection, pending, turn, citation)
    plan = project.plan
    (protection,) = plan.intervals
    profile = protection.profile
    window = report["window"]
    rows = report["frames"]
    track = project.pack.candidate.recording
    times = [Fraction(row["seconds"]) for row in rows]
    if (
        grant is None
        or project.pack.digest() != source.digest
        or project.pack.body_id != profile.subject
        or profile.source_id != "candidate"
        or not any(
            a.event_id == report["event"]
            and a.action.actor_id == profile.subject
            and a.action.kind == profile.source_kind
            for sample in track.events.samples
            if sample.displayed_sample == report["original"]
            for a in sample.actions
        )
        or track.frame != profile.frame
        or track.events.source_timebase != profile.timebase
        or window["project"] != profile.project
        or window["recording_id"] != profile.recording_id
        or window["interval_id"] != profile.rule.interval_id
    ):
        raise ValueError("replay_unavailable")
    if any(len(c.effects) != 1 or c.warning for c in profile.controls):
        raise ValueError("unsupported_control")
    pin = {
        "version": "character-draft-v1",
        "window": window,
        "source": source.digest,
        "evidence": citation["request_id"],
        "subject": profile.subject,
        "rig": profile.rig,
        "plan": plan.fingerprint,
        "profile_revision": profile.revision,
        "evaluation_revision": project.evaluation_revision,
        "cited_seconds": str(times[1]),
    }
    defaults = {control.source: 0 for control in profile.controls}
    settings, when = _edit(saved, pin, defaults, times, change, seconds, step, reset)
    frames = []
    for row in rows:
        tick = row["source_tick"]
        preview = resolve_settings(profile, tick, settings)
        active = {s.source: s.value for s in preview["active"]}
        origin = tuple(row["candidate"]["body"])
        original, other = deepcopy(project.evaluate(tick, origin, defaults.copy()))
        draft, _ = deepcopy(project.evaluate(tick, origin, active.copy()))
        frames.append(
            {
                "sample": row["sample"],
                "seconds": row["seconds"],
                "candidate": row["candidate"],
                "original": original,
                "other": other,
                "draft": draft,
                "active": active,
                "held": [s.source for s in preview["held"]],
                "reason": preview["reason"],
            }
        )

    def stream(name):
        return pose_stream(
            plan,
            (
                (row["source_tick"], frame[name])
                for row, frame in zip(rows, frames, strict=True)
            ),
        )

    motion = compare_motion(plan, stream("original"), stream("draft"), approved=pin["plan"])
    if (
        replay(connection, pending, turn, citation) != report
        or pending.revision() != grant
        or pending.grant_revision is not provider
        or pending.inspection is not source
        or not connection.same_turn(turn)
    ):
        raise ValueError("replay_unavailable")
    if any(s.protected_by and s.gap != 0 for j in motion.joints for s in j.samples):
        raise ValueError("protected_joint_changed")

    def snapshot(time):
        selection = _selection(rows, times, time)
        return {
            "selection": selection,
            "text": _text(motion, frames, selection, settings, pin),
            "draft": dict(**pin, seconds=str(time), settings=settings.copy()),
        }

    result = snapshot(when)
    result["frames"] = frames
    result["motion"] = motion.model_dump(mode="json")
    if include_samples:
        result["samples"] = [snapshot(t) for t in times]
    return result
