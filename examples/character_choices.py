"""Inspect signed hand positions before recording a synthetic character choice."""

import argparse
import json
from pathlib import Path

from kinelab.authority import Event, IntervalRule
from kinelab.character_cohort import Actor, Appearance, Clip, CohortPlan, compare_character
from kinelab.character_decisions import CharacterDecisions
from kinelab.events import Anchor, MotionProfile
from kinelab.observed_motion import CoordinateFrame, Timebase
from kinelab.pairing import Coverage
from kinelab.preview import _fingerprint
from kinelab.profile_motion import Evaluation, Joint, MotionPlan, Pose, Protection

START = {"first": 10, "last": 20}
POSITIONS = {
    "first": {"original": (-1, 2, -2), "turn": (-1, 3, -2), "steady": (-1, 1, -2)},
    "last": {"original": (-1, 0, 2), "turn": (-1, 3, -2), "steady": (-1, 1, 2)},
}


def reversals(points):
    if len(points) != 3 or None in points:
        return None
    a, b, c = points
    return int((b - a) * (c - b) < 0)


def evidence(recording):
    start, xs = START[recording], POSITIONS[recording]
    return {
        "ticks": (start, start + 1, start + 2),
        "positions_cm": xs,
        "reversals": {k: reversals(v) for k, v in xs.items()},
    }


def motion(name, start):
    tick = start + 1
    event = Event(event_id="reach", tick=tick, owner="courier", side="left", path=("a", "b"))
    anchor = Anchor(
        event_id="reach",
        kind="reach",
        role="courier",
        object_id="parcel",
        position=(2, 0, 0),
        tolerance=0,
    )
    profile = MotionProfile(
        version="motion-profile-v1",
        project="demo",
        revision="v1",
        rig="figure",
        source_id=name,
        recording_id=name,
        subject="courier",
        source_kind="reach",
        timebase=Timebase(numerator=1, denominator=30),
        frame=CoordinateFrame(
            frame_id="stage",
            origin="floor",
            axes=("x", "y", "z"),
            handedness="right",
            length_unit="cm",
        ),
        rule=IntervalRule(interval_id="contact", events=(event,), limits=()),
        anchors=(anchor,),
        start_tick=tick,
        end_tick=tick,
        reason="Inspect the hand",
        controls=(),
    )
    hand = Joint(name="hand", key="hand", group="arm")
    hold = Protection(profile=profile, groups=("arm",))
    return MotionPlan(count=3, hz=30, lead_in=start, joints=(hand,), intervals=(hold,))


def clip(plan, variant):
    p = plan.intervals[0].profile
    name = p.recording_id
    poses = tuple(
        Pose(tick=START[name] + i, positions={"hand": (x, 0, 0)})
        for i, x in enumerate(POSITIONS[name][variant])
    )
    stream = Evaluation(plan=plan.fingerprint, frame=p.frame, timebase=p.timebase, poses=poses)
    actor = Actor(character=p.subject, rig=p.rig, evaluation=stream)
    return Clip(source_id=name, recording_id=name, lineup=(actor,))


def compare(variant):
    plans = tuple(motion(k, v) for k, v in START.items())
    context = {
        "split": "demo",
        "dataset_sha256": _fingerprint(POSITIONS),
        "evaluator_sha256": _fingerprint("hand-v1"),
    }
    coverage = Coverage(schema="coverage-v1", windows=list(START), **context)

    def appearance(key):
        clips = tuple(clip(p, key) for p in plans)
        digest = _fingerprint([c.model_dump() for c in clips])
        return Appearance(appearance=digest, clips=clips, **context)

    original = appearance("original")
    plan = CohortPlan(original=original.appearance, motions=plans, coverage=coverage)
    return compare_character(plan, original, appearance(variant), approved=plan.fingerprint)


def book(root, variant):
    if variant not in ("turn", "steady"):
        raise ValueError("invalid_variant")
    scope = f"courier-{variant}"
    return CharacterDecisions(root, scope, "reviewer", lambda: compare(variant), lambda: 1)


def run(args):
    def output(item):
        return item.model_dump(mode="json") | {"reference": item.reference}

    decisions = book(args.root, args.variant)
    if args.history:
        return [output(item) for item in decisions.history()]
    if args.open is not None:
        return output(decisions.reopen(args.open))
    if not args.save:
        return {name: evidence(name) for name in START}
    for row in decisions.source().transitions:
        if row.citation.recording_id == args.recording and row.citation.side == args.side:
            pending = decisions.prepare(row, choice=args.save, note=args.note)
            previous = None if args.after == "empty" else args.after
            pending = pending.model_copy(update={"previous": previous})
            return output(decisions.save(pending))
    raise ValueError("unknown_transition")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("variant", choices=("turn", "steady"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--history", action="store_true")
    action.add_argument("--open")
    action.add_argument("--save", choices=("Keep", "Revise", "Discard"))
    parser.add_argument("--note")
    parser.add_argument("--after")
    parser.add_argument("--recording", choices=START)
    parser.add_argument("--side", choices=("entry", "exit"))
    args = parser.parse_args()
    if args.save and not (args.recording and args.side and args.note and args.after):
        parser.error(
            "Saving needs --recording, --side, --note and --after empty or a reference."
        )
    try:
        print(json.dumps(run(args)))
    except ValueError as error:
        print(json.dumps({"code": str(error)}))
        raise SystemExit(1) from None
