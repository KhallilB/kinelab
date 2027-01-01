"""Try one local courier change at an approved synthetic stop."""

from inspect_neighbors import demo
from reach import pose

from kinelab.authority import Event, IntervalRule
from kinelab.character_studio import CharacterProject
from kinelab.events import Anchor, Control, MotionProfile
from kinelab.profile_motion import Joint, MotionPlan, Protection


def evaluate(tick, origin, settings):
    x, y, z = origin
    points = pose((tick - 7) * 21, 0, 0.25)
    lean = settings.get("lean", 0)
    courier = [
        (x + a, y + b, z + c + (b - points[0][1]) * lean * 0.2 if 1 <= i <= 8 else z + c)
        for i, (a, b, c) in enumerate(points)
    ]
    return courier, pose(24 - (tick - 7) * 3, 0, 0.35)


def courier(launch):
    source = demo(launch, timing=True)
    window = source.incidents.window
    pack = source.load(window)
    track = pack.candidate.recording
    action = track.events.samples[1].actions[0].action
    clock = track.events.source_timebase
    event = Event(
        event_id="reach", tick=8, owner=pack.body_id, side="left", path=("rest", "reach")
    )
    rule = IntervalRule(interval_id=window.interval_id, events=(event,), limits=())
    profile = MotionProfile(
        version="motion-profile-v1",
        project=window.project,
        revision="courier-v1",
        rig="courier",
        source_id="candidate",
        recording_id=window.recording_id,
        subject=pack.body_id,
        source_kind=action.kind,
        timebase=clock,
        frame=track.frame,
        rule=rule,
        anchors=(
            Anchor(
                event_id="reach",
                kind="reach",
                role="courier",
                object_id=pack.object_id,
                position=(4, 1, 0),
                tolerance=0,
            ),
        ),
        start_tick=8,
        end_tick=8,
        reason="The synthetic reach holds posture. Width still changes the silhouette.",
        controls=(
            Control(source="lean", effects=("posture",)),
            Control(source="width", effects=("silhouette",)),
        ),
    )
    names = "pelvis torso head left-shoulder left-elbow left-hand right-shoulder right-elbow right-hand left-hip left-knee left-foot right-hip right-knee right-foot"
    plan = MotionPlan(
        count=3,
        hz=6,
        lead_in=7,
        joints=tuple(
            Joint(name=n, key=n, group="upper" if 1 <= i <= 8 else "base")
            for i, n in enumerate(names.split())
        ),
        intervals=(Protection(profile=profile, groups=("upper",)),),
    )
    return CharacterProject(pack, plan, "reach-v1", evaluate)


if __name__ == "__main__":
    import argparse
    import json
    import re
    from fractions import Fraction
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from investigate import sample

    from kinelab.character_studio import inspect_draft
    from kinelab.context import ReviewConnection

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", type=Path)
    parser.add_argument("--save", type=Path)
    edit = parser.add_mutually_exclusive_group()
    edit.add_argument("--reset", action="store_true")
    for key in ("lean", "width"):
        edit.add_argument("--" + key, choices=(0, 1), type=int)
    parser.add_argument("--step", type=int, choices=(-1, 1), default=0)
    parser.add_argument("--seconds")
    args = parser.parse_args()
    change = None
    for key in ("lean", "width"):
        if getattr(args, key) is not None:
            change = (key, getattr(args, key))
    try:
        if args.seconds is not None and not re.fullmatch(r"[0-9]+(/[0-9]+)?", args.seconds):
            raise ValueError
        seconds = Fraction(args.seconds) if args.seconds is not None else None
        saved = args.open.read_text() if args.open else None
        with TemporaryDirectory() as folder:
            launch, binding, pending = sample(Path(folder) / "inputs")
            connection = ReviewConnection(launch, measurements=binding)
            turn = connection.get_review()["turn_ref"]
            result = inspect_draft(
                connection,
                pending,
                turn,
                pending.cite(connection, turn),
                courier(launch),
                saved=saved,
                change=change,
                step=args.step,
                seconds=seconds,
                reset=args.reset,
            )
        print(result["text"])
        if args.save:
            with args.save.open("x") as output:
                output.write(json.dumps(result["draft"]))
            print("Saved a local draft. Use --open to resume.")
        else:
            print("Preview only. Use --save with a new file to keep this draft.")
    except (ValueError, OSError, ZeroDivisionError):
        parser.exit(
            1,
            "Draft unavailable. Check the current citation, settings and file names. Use a new save path.\n",
        )
