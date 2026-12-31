from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE
from uuid import UUID

import pytest

from kinelab.event_list import (
    Diagnostic,
    DisplayedSample,
    EventList,
    EventListError,
    ObservedAction,
    WindowRef,
    render_event_list,
)
from kinelab.observed_motion import Action, CoordinateFrame, Timebase
from kinelab.recording import (
    ActorPose,
    PoseSample,
    RecordingError,
    RecordingEvidence,
    export_recording,
)


def synthetic_recording():
    window = WindowRef(
        project="robotics", recording_id="practice", revision="r1", interval_id="exchange"
    )
    exchange = (
        ObservedAction(
            event_id="transfer",
            action=Action(actor_id="giver", kind="release"),
        ),
        ObservedAction(
            event_id="transfer",
            action=Action(actor_id="receiver", kind="grip"),
            measurements=(
                Diagnostic(
                    metric_id="grip-force", unit="N", value=Fraction(13, 2), maximum=Fraction(5)
                ),
            ),
        ),
    )
    poses = tuple(
        PoseSample(
            displayed_sample=index,
            source_tick=tick,
            actors=(
                ActorPose(actor_id="giver", xyz=(float(tick), 0.0, 0.0)),
                ActorPose(actor_id="receiver", xyz=(float(10 - tick), 0.0, 0.0)),
            ),
        )
        for index, tick in ((6, 2), (7, 3), (8, 4), (9, 5))
    )
    events = EventList(
        window=window,
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=tuple(
            DisplayedSample(
                displayed_sample=pose.displayed_sample,
                source_tick=pose.source_tick,
                seconds=Fraction(pose.source_tick, 30),
                actions=exchange if pose.displayed_sample == 8 else (),
            )
            for pose in poses
        )
        + (DisplayedSample(displayed_sample=10, source_tick=None, seconds=Fraction(11, 60)),),
    )
    return RecordingEvidence(
        events=events,
        frame=CoordinateFrame(
            frame_id="rig",
            origin="floor",
            axes=("right", "forward", "up"),
            handedness="right",
            length_unit="m",
        ),
        poses=poses,
    )


class FakeSDK:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.records = []
        self.timing = {}
        self.flushed = False
        self.closed = False

    def RecordingStream(self, application_id, *, recording_id):
        assert application_id == "kinelab"
        assert isinstance(recording_id, UUID)
        return self

    def save(self, path):
        self.path = Path(path)
        self.path.write_bytes(b"incomplete")

    def set_time(self, name, *, sequence):
        self.timing[name] = sequence

    def log(self, path, data, *, static=False, strict=True):
        assert strict
        self.records.append(({} if static else dict(self.timing), path, data))

    def flush(self, *, timeout_sec):
        if self.fail:
            raise OSError("synthetic path details")
        self.path.write_bytes(b"complete fake recording")
        self.flushed = True

    def disconnect(self):
        self.closed = True

    @staticmethod
    def Points3D(positions, *, labels):
        return dict(zip(labels, positions, strict=True))

    @staticmethod
    def TextDocument(text):
        return text

    @staticmethod
    def SeriesPoints(*, names, marker_sizes):
        return ("points", names, marker_sizes)

    @staticmethod
    def Scalars(values):
        return tuple(values)

    @staticmethod
    def Clear(*, recursive):
        assert not recursive
        return "cleared"


def _export(evidence, output, sdk):
    return export_recording(
        evidence.events.window,
        output,
        can_inspect=lambda _: True,
        load=lambda _: evidence,
        first_sample=7,
        load_sdk=lambda: sdk,
    )


def test_trim_preserves_pose_source_and_spike_on_one_exact_timeline(tmp_path):
    evidence, sdk = synthetic_recording(), FakeSDK()
    result = _export(evidence, tmp_path / "exchange.rrd", sdk)
    assert result.path.read_bytes() == b"complete fake recording"
    assert S_IMODE(result.path.stat().st_mode) == 0o600
    assert sdk.flushed and sdk.closed
    assert result.sample_count == 4
    assert "Displayed sample 6." not in result.event_text
    assert "Displayed sample 7. Time 1/10 s. Source tick 3." in result.event_text
    assert "grip-force measured 13/2 N. Maximum 5 N. Above maximum." in result.event_text

    assert (
        {},
        "metrics/0",
        ("points", "receiver grip transfer grip-force (N)", 6),
    ) in sdk.records

    samples = {}
    for time, path, payload in sdk.records:
        if time:
            sample = time["displayed_sample"]
            samples.setdefault(sample, {})[path] = (time["recording_time_units"], payload)
    assert set(samples) == {7, 8, 9, 10}
    assert samples[7]["poses"] == (6, {"giver": (3.0, 0.0, 0.0), "receiver": (7.0, 0.0, 0.0)})
    assert samples[8]["poses"] == (8, {"giver": (4.0, 0.0, 0.0), "receiver": (6.0, 0.0, 0.0)})
    assert samples[8]["metrics/0"] == (8, (6.5,))
    moment = samples[8]["sample"][1]
    assert "Time 2/15 s. Source tick 4." in moment
    assert "giver. Action release." in moment and "receiver. Action grip." in moment
    assert "No recorded actions" in samples[9]["sample"][1]
    assert samples[9]["metrics/0"] == (10, "cleared")
    assert samples[10]["poses"] == (11, "cleared")
    assert "Source tick unavailable." in samples[10]["sample"][1]


def test_missing_extra_and_failed_export_preserve_receipt_and_allow_retry(tmp_path):
    evidence = synthetic_recording()
    receipt = tmp_path / "synthetic.receipt"
    receipt.write_bytes(b"synthetic pinned evidence")
    before = sha256(receipt.read_bytes()).hexdigest()
    output = tmp_path / "exchange.rrd"

    def missing(_):
        raise ModuleNotFoundError(name="rerun")

    with pytest.raises(RecordingError, match="recording_extra_missing") as error:
        export_recording(
            evidence.events.window,
            output,
            can_inspect=lambda _: True,
            load=lambda _: evidence,
            load_sdk=lambda: missing("rerun"),
        )
    assert "recording" in error.value.next_step
    sdk = FakeSDK(fail=True)
    with pytest.raises(RecordingError, match="^recording_export_failed$"):
        _export(evidence, output, sdk)
    assert sdk.closed
    assert list(tmp_path.iterdir()) == [receipt]
    assert sha256(receipt.read_bytes()).hexdigest() == before
    text = render_event_list(
        evidence.events.window, can_inspect=lambda _: True, load=lambda _: evidence.events
    )
    assert "Time 2/15 s. Source tick 4." in text and "13/2 N" in text

    _export(evidence, output, FakeSDK())
    with pytest.raises(RecordingError, match="^recording_exists$"):
        _export(evidence, output, FakeSDK())
    assert output.read_bytes() == b"complete fake recording"
    assert sha256(receipt.read_bytes()).hexdigest() == before


def test_pose_source_tick_cannot_be_borrowed_from_adjacent_sample(tmp_path):
    evidence = synthetic_recording()
    wrong = evidence.poses[1].model_copy(update={"source_tick": 4})
    evidence = replace(evidence, poses=(evidence.poses[0], wrong, *evidence.poses[2:]))
    with pytest.raises(RecordingError, match="^pose_sample_mismatch$"):
        _export(evidence, tmp_path / "exchange.rrd", FakeSDK())
    assert not list(tmp_path.iterdir())


def test_diagnostics_denial_precedes_evidence_and_sdk_access(tmp_path):
    def unexpected(*_):
        pytest.fail("diagnostics were opened after denial")

    with pytest.raises(EventListError, match="^diagnostics_denied$"):
        export_recording(
            synthetic_recording().events.window,
            tmp_path / "exchange.rrd",
            can_inspect=lambda _: False,
            load=unexpected,
            load_sdk=unexpected,
        )


@pytest.mark.parametrize("ambiguous", [False, True])
def test_series_follow_action_identity_when_input_order_reverses(tmp_path, ambiguous):
    evidence = synthetic_recording()
    lead, before, exchange, after, gap = evidence.events.samples
    _, grip = exchange.actions
    force = grip.measurements[0].model_copy(update={"value": Fraction(1)})
    push = ObservedAction(
        event_id=grip.event_id,
        action=Action(actor_id="receiver", kind="grip" if ambiguous else "push"),
        measurements=(force,),
    )
    events = evidence.events.model_copy(
        update={
            "samples": (
                lead,
                before,
                exchange.model_copy(update={"actions": (grip, push)}),
                after.model_copy(update={"actions": (push, grip)}),
                gap,
            )
        }
    )
    evidence = replace(evidence, events=events)
    output = tmp_path / "exchange.rrd"
    sdk = FakeSDK()
    if ambiguous:
        with pytest.raises(RecordingError, match="^ambiguous_metric_series$"):
            _export(evidence, output, sdk)
        assert not output.exists()
        return

    _export(evidence, output, sdk)
    metric_logs = {}
    labels = {}
    for time, path, payload in sdk.records:
        if not time and path.startswith("metrics/"):
            labels[path] = payload[1]
        elif time and path.startswith("metrics/") and payload != "cleared":
            metric_logs.setdefault(time["displayed_sample"], {})[path] = payload
    assert metric_logs == {
        8: {"metrics/0": (6.5,), "metrics/1": (1.0,)},
        9: {"metrics/0": (6.5,), "metrics/1": (1.0,)},
    }
    assert "receiver grip " in labels["metrics/0"]
    assert "receiver push " in labels["metrics/1"]


def test_staging_cleanup_failure_preserves_successful_publication(tmp_path, monkeypatch):
    import tempfile

    class CleanupFails(tempfile.TemporaryDirectory):
        def __exit__(self, *args):
            super().__exit__(*args)
            raise OSError("synthetic staging cleanup failure")

    monkeypatch.setattr("kinelab.recording.TemporaryDirectory", CleanupFails)
    evidence = synthetic_recording()
    output = tmp_path / "exchange.rrd"
    result = _export(evidence, output, FakeSDK())
    assert result.path == output
    assert result.cleanup_pending is True
    assert output.read_bytes() == b"complete fake recording"
