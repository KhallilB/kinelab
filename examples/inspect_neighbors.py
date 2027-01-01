"""Inspect the synthetic contact in a temporary chat or a local contact sheet."""

import argparse
import asyncio
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from kinelab.context import ReviewConnection
from kinelab.event_list import Diagnostic, DisplayedSample, EventList, ObservedAction, WindowRef
from kinelab.inspection_pack import Comparison, Estimate, Inspection, Track, contact_sheet
from kinelab.layer_coverage import LayerClock
from kinelab.observed_motion import Action, CoordinateFrame, Timebase
from kinelab.recording import ActorPose, PoseSample, RecordingEvidence, export_recording
from kinelab.review_mcp import serve
from kinelab.review_queue import IncidentReview, review_incident


def demo(launch, *, gap=False, timing=False):
    window = WindowRef(
        project="movement", recording_id="demo", revision="partial", interval_id="stop"
    )
    if timing:
        window = WindowRef(
            project="movement",
            recording_id="recording-a",
            revision="timing-groups-v1",
            interval_id="stop",
        )
    contact = ObservedAction(
        event_id="contact",
        action=Action(kind="stop", actor_id="runner"),
        measurements=(
            Diagnostic(metric_id="force", unit="N", value=Fraction(6), maximum=Fraction(5)),
        ),
    )
    ticks = (7, 8) if gap else (7, 8, 9)

    def samples(offset):
        def actions(tick):
            if not timing:
                return (contact,) if tick == 8 else ()
            values = (90, 120, 210) if offset else (90, 180, 150)
            value = Diagnostic(
                metric_id="arrival",
                unit="s",
                value=Fraction(values[tick - 7]),
                maximum=Fraction(110),
            )
            return (contact.model_copy(update={"measurements": (value,)}),)

        return EventList(
            window=window,
            source_timebase=Timebase(numerator=1, denominator=6),
            samples=tuple(
                DisplayedSample(
                    displayed_sample=tick,
                    seconds=Fraction(tick, 6),
                    source_tick=tick,
                    actions=actions(tick),
                )
                for tick in ticks
            ),
        )

    frame = CoordinateFrame(
        frame_id="court",
        origin="corner",
        axes=("right", "up", "depth"),
        handedness="right",
        length_unit="m",
    )

    def track(offset):
        poses = tuple(
            PoseSample(
                displayed_sample=tick,
                source_tick=tick,
                actors=(
                    ActorPose(actor_id="ball", xyz=(tick - 5 + offset, 1, 0)),
                    ActorPose(actor_id="runner", xyz=(tick - 5, 2, 0)),
                ),
            )
            for tick in ticks
        )
        observations = {7: {"front": 0, "back": 2}, 8: {"front": 1, "back": 2}}
        if not gap:
            observations[9] = {"front": 1} if offset else {"front": 1, "back": 3}
        return Track(
            recording=RecordingEvidence(frame=frame, events=samples(offset), poses=poses),
            observations=observations,
        )

    estimates = {7: Estimate(xyz=(3.25, 1, 0), uncertainty=0.25)}
    if not gap:
        estimates[9] = Estimate(xyz=(4.75, 1, 0), uncertainty=0.25)
    pack = Comparison(
        estimates=estimates,
        baseline=track(0),
        candidate=track(1),
        object_id="ball",
        body_id="runner",
        width=8,
        height=4,
        clocks=(
            LayerClock(name="front", frames=3, fps=3, offset=0),
            LayerClock(name="back", frames=4, fps=2, offset=0),
        ),
    )
    events = pack.candidate.recording.events
    source = IncidentReview(
        launch.read_bytes(),
        window,
        sha256(events.model_dump_json().encode()).hexdigest(),
        lambda ref: ref == window,
        lambda _: events,
    )
    return Inspection(source, pack.digest(), lambda _: pack)


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--serve", action="store_true")
    modes.add_argument("--sheet", type=Path)
    modes.add_argument("--record", type=Path)
    parser.add_argument("--gap", action="store_true")
    args = parser.parse_args()
    launch = Path(__file__).parent / "verified-run" / "runs.toml"
    try:
        source = demo(launch, gap=args.gap)
        if args.serve:
            asyncio.run(serve(launch, inspection=source))
            return
        connection = ReviewConnection(launch)
        turn = connection.get_review().get("turn_ref", "")
        row = review_incident(connection, source.incidents, turn_ref=turn, direction="first")
        if row["status"] != "ready":
            raise ValueError
        if args.record:
            export_recording(
                source.incidents.window,
                args.record,
                can_inspect=source.incidents.can_inspect,
                load=lambda ref: source.load(ref).candidate.recording,
            )
            print("Saved the candidate recording. Seek to sample 8.")
            return
        html = contact_sheet(connection, source, turn_ref=turn, event_ref=row["event_ref"])
        with args.sheet.open("x", encoding="utf-8") as output:
            output.write(html)
        print("Saved the contact sheet and text index. Open the HTML file offline.")
    except (ValueError, OSError):
        parser.exit(
            1, "Could not finish. Check access, installed extras and a new output path.\n"
        )


if __name__ == "__main__":
    main()
