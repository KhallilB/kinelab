"""Reopen a verified synthetic frame only after a reviewer chooses it."""

import argparse
import asyncio
import json
import logging
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from resume_review import sample as resume_sample

from kinelab.context import ReviewConnection
from kinelab.event_list import Diagnostic, DisplayedSample, EventList, ObservedAction, WindowRef
from kinelab.observed_motion import Action, Timebase
from kinelab.review_mcp import serve
from kinelab.review_return import PendingReturn, Pin


def sample(root):
    launch, options = resume_sample(root, "complete")
    window = WindowRef(
        project="movement", recording_id="trial", revision="r1", interval_id="stop"
    )
    arrival = Diagnostic(
        metric_id="arrival", unit="s", value=Fraction(180), maximum=Fraction(357, 2)
    )
    events = EventList(
        window=window,
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=tuple(
            DisplayedSample(
                displayed_sample=i,
                source_tick=i,
                seconds=Fraction(i, 30),
                actions=(
                    ObservedAction(
                        event_id="turn",
                        action=Action(kind="stop", actor_id="runner"),
                        measurements=(arrival,) if i == 8 else (),
                    ),
                ),
            )
            for i in (8, 10, 12)
        ),
    )
    data = events.model_dump_json().encode()
    source = root / "events.json"
    source.write_bytes(data)
    pin = Pin(
        options["resume"].request,
        window,
        "turn",
        "runner",
        "draft-a",
        "side",
        ("path", "pose"),
        sha256(data).hexdigest(),
        original=8,
        destination=10,
        destination_tick=10,
    )
    pending = PendingReturn(pin, lambda: pin, source.read_bytes, selection=pin.original)
    pending.selection = 12
    return launch, options, pending


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--accept", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        path, options, pending = sample(Path(folder) / "sample")
        if args.serve:
            logging.disable(logging.CRITICAL)
            asyncio.run(serve(path, **options, pending=pending))
        else:
            connection = ReviewConnection(path, **options)
            offer = pending.cite(connection, connection.get_review()["turn_ref"])
            print(json.dumps(offer, indent=2))
            if args.accept:
                result = pending.choose(connection, offer, accept=True)
                if result["status"] != "ready":
                    raise SystemExit(result["next_step"])
            print(f"Current frame: {pending.selection}")
