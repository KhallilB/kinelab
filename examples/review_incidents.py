"""Navigate synthetic incidents from the keyboard or a temporary MCP session."""

import argparse
import asyncio
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from textwrap import fill

from kinelab.context import ReviewConnection
from kinelab.event_list import Diagnostic, DisplayedSample, EventList, ObservedAction, WindowRef
from kinelab.observed_motion import Action, Timebase
from kinelab.review_mcp import serve
from kinelab.review_queue import DIRECTIONS, IncidentReview, review_incident


def sample(frame, value):
    actions = ()
    if value is not None:
        diagnostic = Diagnostic(
            metric_id="drift", unit="mm", value=Fraction(value), maximum=Fraction(2)
        )
        actions = (
            ObservedAction(
                event_id=f"stop-{frame}",
                action=Action(kind="stop", actor_id="runner"),
                measurements=(diagnostic,),
            ),
        )
    return DisplayedSample(
        displayed_sample=frame,
        seconds=Fraction(frame, 30),
        source_tick=frame if actions else None,
        actions=actions,
    )


def text(row):
    if row["status"] != "ready":
        print(fill(row["next_step"], 40))
        return
    print(f"Filter {row['metric'] or 'all'}")
    print(f"{row['visible']} of {row['total']} violations shown")
    print(f"Measurements {row['support']}")
    if row["missing"]:
        print(f"Missing frames {row['missing']}")
        print(f"First gap at frame {row['first_gap']}")
    if row["clear_filter"]:
        print("Clear filter with clear.")
    item = row["incident"]
    if item:
        print(f"{item['event']} at tick {item['source_tick']}")
        print(f"Time {item['seconds']} s")
        print(f"{item['metric']} maximum {item['maximum']} {item['unit']}")
        print(f"Before {item['before'] or 'unknown'}, after {item['after']} {item['unit']}")
    print(f"Playback tick {row['playback_tick']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    launch = Path(__file__).parent / "verified-run" / "runs.toml"
    try:
        approved = launch.read_bytes()
    except OSError:
        approved = b""
    events = EventList(
        window=WindowRef(
            project="movement", recording_id="demo", revision="partial", interval_id="stop"
        ),
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=(sample(11, 6), sample(9, None), sample(7, 1), sample(10, 5), sample(8, 3)),
    )
    source = IncidentReview(
        approved,
        events.window,
        sha256(events.model_dump_json().encode()).hexdigest(),
        lambda window: window == events.window,
        lambda _: events,
    )
    if args.serve:
        asyncio.run(serve(launch, incidents=source))
        return
    if not args.json:
        print("first, next, previous, filter speed")
        print("clear, seek, quit. Press Enter.")
    connection = ReviewConnection(launch)
    turn = connection.get_review().get("turn_ref", "")
    metric = ref = None
    playback = 7
    for line in sys.stdin:
        command = line.strip()
        if command == "quit":
            break
        if command.startswith("filter "):
            metric = command[7:]
        elif command == "clear":
            metric = None
        elif command not in (*DIRECTIONS, "seek"):
            continue
        row = review_incident(
            connection,
            source,
            turn_ref=turn,
            event_ref=ref,
            direction=command if command in DIRECTIONS else "current",
            metric=metric,
        )
        if row["status"] == "ready":
            ref = row["event_ref"]
            if command == "seek" and row["incident"]:
                playback = row["incident"]["source_tick"]
            row["playback_tick"] = playback
        if args.json:
            print(json.dumps(row))
        else:
            text(row)


if __name__ == "__main__":
    main()
