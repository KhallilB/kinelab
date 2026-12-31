"""Export a locally authorized diagnostic replay to a new Rerun recording."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from math import lcm
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory
from typing import Annotated, Any
from uuid import uuid4

from pydantic import Field

from .event_list import (
    DisplayedSample,
    EventList,
    EventListError,
    WindowRef,
    _call_host,
    _Model,
    _require_access,
    _text,
)
from .observed_motion import CoordinateFrame
from .pairing import Identifier

type _Coordinate = Annotated[float, Field(ge=-3.4e38, le=3.4e38)]
type _Series = tuple[str, str, str, str, str]

_I64_MAX = 2**63 - 2
_INSTALL = "Install the locked recording extra, or open the plain text event list."
_RETRY = "Retry with a new local .rrd path, or open the plain text event list."


class RecordingError(ValueError):
    def __init__(self, code: str, *, next_step: str = _RETRY) -> None:
        super().__init__(code)
        self.next_step = next_step


class ActorPose(_Model):
    actor_id: Identifier
    xyz: tuple[_Coordinate, _Coordinate, _Coordinate]


class PoseSample(_Model):
    displayed_sample: int
    source_tick: int
    actors: tuple[ActorPose, ...] = Field(min_length=1)


@dataclass(frozen=True, kw_only=True)
class RecordingEvidence:
    events: EventList
    frame: CoordinateFrame
    poses: tuple[PoseSample, ...]


@dataclass(frozen=True, kw_only=True)
class RecordingExport:
    path: Path
    event_text: str
    sample_count: int
    cleanup_pending: bool = False


def _validate(evidence: RecordingEvidence, window: WindowRef) -> RecordingEvidence:
    if not isinstance(evidence, RecordingEvidence):
        raise RecordingError("invalid_recording")
    try:
        events = EventList.model_validate(evidence.events)
        frame = CoordinateFrame.model_validate(vars(evidence.frame))
        poses = tuple(PoseSample.model_validate(pose) for pose in evidence.poses)
    except (TypeError, ValueError, RecursionError):
        raise RecordingError("invalid_recording") from None
    if events.window != window:
        raise RecordingError("window_mismatch")
    by_sample = {pose.displayed_sample: pose for pose in poses}
    observed = {
        sample.displayed_sample for sample in events.samples if sample.source_tick is not None
    }
    if len(by_sample) != len(poses) or observed != by_sample.keys():
        raise RecordingError("pose_sample_mismatch")
    for sample in events.samples:
        if sample.source_tick is None:
            continue
        pose = by_sample[sample.displayed_sample]
        actors = {actor.actor_id for actor in pose.actors}
        if (
            pose.source_tick != sample.source_tick
            or len(actors) != len(pose.actors)
            or any(observation.action.actor_id not in actors for observation in sample.actions)
        ):
            raise RecordingError("pose_sample_mismatch")
    return RecordingEvidence(events=events, frame=frame, poses=poses)


def _metric_values(sample: DisplayedSample) -> dict[_Series, float]:
    values: dict[_Series, float] = {}
    for observation in sample.actions:
        for metric in observation.measurements:
            key = (
                observation.action.actor_id,
                observation.action.kind,
                observation.event_id,
                metric.metric_id,
                metric.unit,
            )
            if key in values:
                raise RecordingError("ambiguous_metric_series")
            values[key] = float(metric.value)
    return values


def _log(
    sdk: Any, stream: Any, evidence: RecordingEvidence, visible: EventList, denominator: int
) -> None:
    frame = evidence.frame
    source_clock = visible.source_timebase
    stream.log(
        "clock",
        sdk.TextDocument(
            f"Recording time unit: 1/{denominator} s. "
            f"Source tick: {source_clock.numerator}/{source_clock.denominator} s. "
            f"Frame {frame.frame_id}, origin {frame.origin}, {frame.handedness}-handed axes "
            f"{', '.join(frame.axes)}, positions in {frame.length_unit}."
        ),
        static=True,
        strict=True,
    )
    poses = {pose.displayed_sample: pose.actors for pose in evidence.poses}
    indexes: dict[_Series, int] = {}
    active: set[_Series] = set()
    for sample in visible.samples:
        stream.set_time("displayed_sample", sequence=sample.displayed_sample)
        stream.set_time("recording_time_units", sequence=int(sample.seconds * denominator))
        actors = poses.get(sample.displayed_sample, ())
        if actors:
            positions = [actor.xyz for actor in actors]
            labels = [actor.actor_id for actor in actors]
            stream.log("poses", sdk.Points3D(positions, labels=labels), strict=True)
        else:
            stream.log("poses", sdk.Clear(recursive=False), strict=True)
        stream.log(
            "sample",
            sdk.TextDocument(_text(visible.model_copy(update={"samples": (sample,)}))),
            strict=True,
        )

        values = _metric_values(sample)
        for key in sorted(active - values.keys()):
            stream.log(f"metrics/{indexes[key]}", sdk.Clear(recursive=False), strict=True)
        for key, reading in values.items():
            if key not in indexes:
                indexes[key] = len(indexes)
                actor, action, event, metric, unit = key
                stream.log(
                    f"metrics/{indexes[key]}",
                    sdk.SeriesPoints(
                        names=f"{actor} {action} {event} {metric} ({unit})", marker_sizes=6
                    ),
                    static=True,
                    strict=True,
                )
            stream.log(f"metrics/{indexes[key]}", sdk.Scalars((reading,)), strict=True)
        active = set(values)


def _stage(
    sdk: Any, pending: Path, evidence: RecordingEvidence, visible: EventList, denominator: int
) -> None:
    stream = sdk.RecordingStream("kinelab", recording_id=uuid4())
    try:
        stream.save(pending)
        _log(sdk, stream, evidence, visible, denominator)
        stream.flush(timeout_sec=30)
    finally:
        stream.disconnect()
    status = pending.lstat()
    if not S_ISREG(status.st_mode) or status.st_size == 0:
        raise RecordingError("recording_export_failed")


def export_recording(
    window: WindowRef,
    destination: Path,
    *,
    can_inspect: Callable[[WindowRef], bool],
    load: Callable[[WindowRef], RecordingEvidence],
    first_sample: int | None = None,
    load_sdk: Callable[[], Any] | None = None,
) -> RecordingExport:
    """Save an authorized derived copy to a new path selected by the local operator."""
    try:
        window = WindowRef.model_validate(window)
    except ValueError:
        raise EventListError("invalid_window") from None
    _require_access(window, can_inspect)
    evidence = _validate(_call_host(load, window, failure="diagnostics_unavailable"), window)
    _require_access(window, can_inspect)

    if first_sample is not None and type(first_sample) is not int:
        raise RecordingError("invalid_first_sample")
    samples = tuple(
        sample
        for sample in sorted(evidence.events.samples, key=lambda item: item.displayed_sample)
        if first_sample is None or sample.displayed_sample >= first_sample
    )
    if not samples:
        raise RecordingError("no_visible_samples")
    denominator = lcm(*(sample.seconds.denominator for sample in evidence.events.samples))
    if any(
        not -_I64_MAX <= sample.displayed_sample <= _I64_MAX
        or not -_I64_MAX <= sample.seconds * denominator <= _I64_MAX
        for sample in samples
    ):
        raise RecordingError("recording_clock_out_of_range")
    if destination.suffix != ".rrd":
        raise RecordingError("invalid_recording_path")
    if os.path.lexists(destination):
        raise RecordingError("recording_exists")

    visible = evidence.events.model_copy(update={"samples": samples})
    try:
        event_text = _text(visible)
        sdk = import_module("rerun") if load_sdk is None else load_sdk()
    except ImportError:
        raise RecordingError("recording_extra_missing", next_step=_INSTALL) from None
    except Exception:  # noqa: BLE001
        raise RecordingError("recording_export_failed") from None
    linked = False
    cleanup_pending = False
    try:
        with TemporaryDirectory(prefix=".recording-", dir=destination.parent) as staging:
            pending = Path(staging) / "recording.rrd"
            _stage(sdk, pending, evidence, visible, denominator)
            pending.chmod(0o600)
            _require_access(window, can_inspect)
            os.link(pending, destination)
            linked = True
    except OSError as error:
        if linked:
            cleanup_pending = True
        elif isinstance(error, FileExistsError):
            raise RecordingError("recording_exists") from None
        else:
            raise RecordingError("recording_export_failed") from None
    except (EventListError, RecordingError):
        raise
    except Exception:  # noqa: BLE001
        raise RecordingError("recording_export_failed") from None
    return RecordingExport(
        path=destination,
        event_text=event_text,
        sample_count=len(samples),
        cleanup_pending=cleanup_pending,
    )
