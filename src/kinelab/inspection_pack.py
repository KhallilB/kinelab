"""Inspect an approved incident and its immediate displayed neighbors."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256

from pydantic import Field

from .event_list import WindowRef, _call_host, _Model
from .layer_coverage import LayerClock
from .pairing import Identifier
from .recording import RecordingEvidence, _Coordinate, _validate
from .review_queue import IncidentReview, _stop, review_incident


class Track(_Model):
    recording: RecordingEvidence
    observations: dict[int, dict[Identifier, int]]


class Estimate(_Model):
    xyz: tuple[_Coordinate, _Coordinate, _Coordinate]
    uncertainty: float = Field(ge=0, allow_inf_nan=False)


class Comparison(_Model):
    estimates: dict[int, Estimate] = Field(default_factory=dict)
    baseline: Track
    candidate: Track
    clocks: tuple[LayerClock, ...] = ()
    object_id: Identifier
    body_id: Identifier
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    def digest(self):
        return sha256(self.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True)
class Inspection:
    incidents: IncidentReview
    digest: str
    load: Callable[[WindowRef], Comparison]


def _track(track, window, clocks):
    recording = _validate(track.recording, window)
    if any(
        name not in clocks or not 0 <= frame < clocks[name].frames
        for layers in track.observations.values()
        for name, frame in layers.items()
    ):
        raise ValueError
    poses = {pose.displayed_sample: pose for pose in recording.poses}
    return recording, poses


def _read(pack, source, incident):
    clocks = {clock.name: LayerClock.model_validate(vars(clock)) for clock in pack.clocks}
    window = source.incidents.window
    baseline, left = _track(pack.baseline, window, clocks)
    candidate, right = _track(pack.candidate, window, clocks)
    events = candidate.events
    if (
        pack.digest() != source.digest
        or len(clocks) != len(pack.clocks)
        or sha256(events.model_dump_json().encode()).hexdigest()
        != source.incidents.events_sha256
        or baseline.frame != candidate.frame
        or baseline.events.source_timebase != events.source_timebase
        or pack.body_id == pack.object_id
    ):
        raise ValueError
    baseline_samples = {s.displayed_sample: s for s in baseline.events.samples}
    candidate_samples = {s.displayed_sample: s for s in events.samples}
    timebase = events.source_timebase
    hz = Fraction(timebase.denominator, timebase.numerator)
    frames = []
    center = incident["sample"]
    for index in range(center - 1, center + 2):
        baseline_sample = baseline_samples.get(index)
        candidate_sample = candidate_samples.get(index)
        if (
            baseline_sample
            and candidate_sample
            and baseline_sample.seconds != candidate_sample.seconds
        ):
            raise ValueError
        sample = candidate_sample or baseline_sample
        measured = right.get(index) or left.get(index)
        tick = measured.source_tick if measured else None
        estimate = pack.estimates.get(tick) if index in right else None
        row = {
            "sample": index,
            "source_tick": tick,
            "seconds": str(sample.seconds) if sample else None,
            "estimate": list(estimate.xyz) if estimate else None,
            "uncertainty": estimate.uncertainty if estimate else None,
            "planned": {key: c.frame_at(tick, hz=hz) for key, c in clocks.items()}
            if tick is not None
            else {},
        }
        for name, track, poses in (
            ("baseline", pack.baseline, left),
            ("candidate", pack.candidate, right),
        ):
            pose = poses.get(index)
            if pose is None:
                row[name] = None
                continue
            if pose.source_tick != tick:
                raise ValueError
            actors = {
                actor.actor_id: list(actor.xyz)
                for actor in pose.actors
                if actor.actor_id in (pack.object_id, pack.body_id)
            }
            observed = track.observations.get(tick, {})
            row[name] = {
                "object": actors.get(pack.object_id),
                "body": actors.get(pack.body_id),
                "layers": {key: observed.get(key) for key in clocks},
            }
        frames.append(row)
    return {
        "status": "ready",
        "event": incident["event"],
        "revision": window.revision,
        "unit": candidate.frame.length_unit,
        "axes": list(candidate.frame.axes),
        "fps": {key: c.fps for key, c in clocks.items()},
        "frames": frames,
    }


def _inspect(connection, source, turn_ref, event_ref):
    def current():
        return review_incident(
            connection,
            source.incidents,
            turn_ref=turn_ref,
            direction="current",
            event_ref=event_ref,
        )

    if not isinstance(event_ref, str):
        return _stop("invalid_request"), None
    selected = current()
    if selected["status"] != "ready":
        return selected, None
    try:
        pack = Comparison.model_validate(
            _call_host(source.load, source.incidents.window, failure="stale")
        )
        result = _read(pack, source, selected["incident"])
    except (ValueError, TypeError, RecursionError):
        return _stop("stale"), None
    if (latest := current())["status"] != "ready":
        return latest, None
    return result, pack


def inspect_neighbors(connection, source, *, turn_ref, event_ref):
    return _inspect(connection, source, turn_ref, event_ref)[0]
