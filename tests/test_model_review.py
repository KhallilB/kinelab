import json
import os
import subprocess
import sys
from pathlib import Path
from runpy import run_path

import pytest

from kinelab.authority import AuthorityPolicy
from kinelab.model_review import Playback, Report, ReviewPlan, Source, compare_models
from kinelab.observed_motion import Timebase
from kinelab.training_run import inspect_checkpoint, train_step

sample = run_path("examples/training_resume.py")["sample"]


def fixture(root, *, control="mean", validation_loss=False, peak=False):
    recipe, options = sample()
    refs = []
    for name, width in (("kept", 2), ("candidate", 3)):
        (root / name).mkdir()
        current = recipe.model_copy(update={"width": width, "lookahead": width - 2})
        options["is_approved"] = current.fingerprint.__eq__
        refs.append(train_step(root / name, current, previous=None, **options))

    data = {}
    sources = []
    for i, split in enumerate(("development", "development", "validation", "validation")):
        signal = (4, 3, 3) if peak else (4, 4, 4)
        data[str(i)] = playback = Playback(
            recording=f"{i} 0 0 0 0".encode(),
            perturbations=tuple(
                (j, *signal, i + 4 if validation_loss else 0) for j in range(3)
            ),
        )
        sources.append(
            Source(
                source=str(i),
                group=f"g{i}",
                split=split,
                recording_sha256=playback.recording_sha256,
                digest=playback.digest,
            )
        )

    plan = ReviewPlan(
        kept=refs[0],
        candidate=refs[1],
        sources=tuple(sources),
        authority=AuthorityPolicy(
            project="demo", timebase=Timebase(numerator=1, denominator=60), intervals=None
        ),
        control=control,
        tolerance=0,
        minimum_support=2,
    )

    def predict(checkpoint, window):
        if checkpoint.recipe.width == 2:
            return window[-1]
        if peak:
            return 5 if window[1:] == (3, 0) else 0
        return 15 if validation_loss and window[-1] >= 6 else 0

    return (
        plan,
        data,
        {"is_approved": plan.fingerprint.__eq__, "read": data.get, "predict": predict},
    )


def test_validation_loss_withholds_despite_development_gain(tmp_path):
    pytest.importorskip("scipy")
    plan, _, options = fixture(tmp_path, validation_loss=True)
    report = compare_models(tmp_path, plan, **options)
    dev, validation = report.cohorts
    assert dev.effect < 0 < validation.effect
    assert (dev.sources, validation.sources) == (2, 2)
    assert validation.status == "regression"
    assert report.recommendation == "withheld"


def test_moving_peak_keeps_both_same_frame_values_and_counts_sources(tmp_path):
    plan, _, options = fixture(tmp_path, peak=True)
    report = compare_models(tmp_path, plan, **options)
    dev = json.loads(report.model_dump_json())["cohorts"][0]
    assert (dev["sources"], dev["comparisons"]) == (2, 6)
    row = dev["rows"][1]
    assert row["candidate"] < row["kept"]
    assert row["kept_peak"] == {"frame": 1, "kept": 4, "candidate": 0}
    assert row["candidate_peak"] == {"frame": 3, "kept": 3, "candidate": 5}
    assert "peak_loss" in row["failures"]
    assert report.recommendation == "withheld"
    for detail in (
        "2 sources, 6 comparisons",
        "peak_loss",
        "frame 1 kept 4.0 candidate 0.0",
        "frame 3 kept 3.0 candidate 5.0",
    ):
        assert detail in report.text()


def test_equal_window_control_and_untouched_damage(tmp_path):
    plan, _, options = fixture(tmp_path)
    options["predict"] = lambda model, w: w[-1] if len(w) == 2 else 1
    report = compare_models(tmp_path, plan, **options)
    untouched, noisy = report.cohorts[0].rows[:2]
    assert (untouched.source, untouched.trial, untouched.kept, untouched.candidate) == (
        "0",
        0,
        0,
        1,
    )
    assert noisy.control == pytest.approx(28 / 9)
    assert report.omitted_start == report.omitted_end == 1
    assert "untouched" in report.text()
    assert report.recommendation == "withheld"


@pytest.mark.parametrize("missing", ["control", "validation"])
def test_missing_evidence_leaves_kept_checkpoint_unchanged(tmp_path, missing):
    plan, data, options = fixture(tmp_path, control=None if missing == "control" else "mean")
    if missing == "validation":
        del data["3"]
    report = compare_models(tmp_path, plan, **options)
    assert report.recommendation == "withheld"
    assert ("missing_control" if missing == "control" else "missing_source") in report.text()
    assert inspect_checkpoint(tmp_path / "kept", plan.kept).model_revision == report.kept


def test_reservation_precedes_access_and_survives_a_lost_reply(tmp_path):
    plan, _, options = fixture(tmp_path)
    reads = []

    def lost(name):
        reads.append(name)
        raise ConnectionError

    options["read"] = lost
    with pytest.raises(ValueError, match="unavailable"):
        compare_models(tmp_path, plan, **options)
    with pytest.raises(ValueError, match="evaluation_used"):
        compare_models(tmp_path, plan, **options)
    assert reads == ["0"]


def test_clean_pairs_include_temporal_context_and_event_limits(tmp_path):
    pytest.importorskip("scipy")
    plan, _, options = fixture(tmp_path)
    report = compare_models(tmp_path, plan, **options)
    assert report.recommendation == "human_review"
    assert report.kept != report.candidate
    assert report.kept_lookahead == 0 and report.candidate_lookahead == 1
    assert report.control == "mean"
    assert report.cohorts[0].rows[0].authority.status == "inapplicable"
    assert "inapplicable" in report.text()


def test_missing_required_movement_evidence_blocks_review(tmp_path):
    from kinelab.authority import Event, IntervalRule

    plan, _, options = fixture(tmp_path)
    event = Event(event_id="pass", owner="one", side="left", tick=1, path=())
    rule = IntervalRule(interval_id="transfer", events=(event,), limits=())
    plan = plan.model_copy(
        update={"authority": plan.authority.model_copy(update={"intervals": (rule,)})}
    )
    options["is_approved"] = plan.fingerprint.__eq__
    report = compare_models(tmp_path, plan, **options)
    assert report.recommendation == "withheld"
    assert report.cohorts[0].rows[0].authority.interval_id == "transfer"
    assert "insufficient" in report.text()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("approval", "approval_required"),
        ("tamper", "checkpoint_unavailable"),
        ("train", "split_conflict"),
        ("locked", "split"),
        ("repeated", "repeated_source"),
    ],
)
def test_refuses_plan_or_model_substitutions_before_read(tmp_path, change, reason):
    plan, _, options = fixture(tmp_path)
    reads = []
    options["read"] = reads.append
    if change == "approval":
        plan = plan.model_copy(update={"tolerance": 1})
    elif change == "tamper":
        (tmp_path / "candidate" / "step-1.json").write_bytes(b"bad")
    else:
        update = {
            "train": {"group": "take"},
            "locked": {"split": "locked"},
            "repeated": {"group": "g2"},
        }[change]
        plan = plan.model_copy(
            update={"sources": (plan.sources[0].model_copy(update=update), *plan.sources[1:])}
        )
        options["is_approved"] = plan.fingerprint.__eq__
    with pytest.raises(ValueError, match=reason):
        compare_models(tmp_path, plan, **options)
    assert not reads
    assert not (tmp_path / "evaluation.used").exists()


def test_relabelled_playback_with_new_noise_cannot_count_as_a_new_source(tmp_path):
    plan, data, options = fixture(tmp_path)
    data["2"] = Playback(
        recording=data["0"].recording + b" ", perturbations=data["2"].perturbations[:1]
    )
    sources = list(plan.sources)
    sources[2] = sources[2].model_copy(
        update={"digest": data["2"].digest, "recording_sha256": data["2"].recording_sha256}
    )
    plan = plan.model_copy(update={"sources": tuple(sources)})
    options["is_approved"] = plan.fingerprint.__eq__
    with pytest.raises(ValueError, match="repeated_source"):
        compare_models(tmp_path, plan, **options)


def test_revocation_during_read_stops_before_prediction(tmp_path):
    plan, data, options = fixture(tmp_path)
    allowed = True

    def read(name):
        nonlocal allowed
        allowed = False
        return data[name]

    options.update(
        read=read, is_approved=lambda key: allowed, predict=lambda *_: pytest.fail("ran")
    )
    with pytest.raises(ValueError, match="approval_required"):
        compare_models(tmp_path, plan, **options)


def test_relabelled_training_recording_stops_before_validation_access(tmp_path):
    from hashlib import sha256

    plan, data, options = fixture(tmp_path)
    recording = sample()[1]["reader"]("clip")
    assert recording == b"0 2 3 7"
    data["2"] = Playback(
        recording=recording, perturbations=tuple((0, 2, 3, n) for n in (9, 10, 11))
    )
    sources = list(plan.sources)
    sources[2] = sources[2].model_copy(
        update={"digest": data["2"].digest, "recording_sha256": sha256(recording).hexdigest()}
    )
    plan = plan.model_copy(update={"sources": tuple(sources)})
    reads = []
    options.update(
        is_approved=plan.fingerprint.__eq__,
        read=lambda s: reads.append(s) or data[s],
        predict=lambda c, w: w[1] if w[1] in (2, 3) else 0,
    )
    with pytest.raises(ValueError, match="split_conflict"):
        compare_models(tmp_path, plan, **options)
    assert not reads


def test_peak_loss_text_preserves_small_differences(tmp_path):
    plan, _, options = fixture(tmp_path)
    options["predict"] = lambda model, w: 1.0 if len(w) == 2 else 1.0000001
    report = compare_models(tmp_path, plan, **options)
    row = report.cohorts[0].rows[0]
    assert "peak_loss" in row.failures
    for label in ("kept", "candidate"):
        assert f"{label} peak frame 1 kept 1.0 candidate 1.0000001" in report.text()


def test_changed_bytes_with_identical_values_do_not_match_recording_pin(tmp_path):
    plan, data, options = fixture(tmp_path)
    playback = data["0"]
    data["0"] = playback.model_copy(update={"recording": playback.recording + b" "})
    assert data["0"].digest == playback.digest
    with pytest.raises(ValueError, match="recording_changed"):
        compare_models(tmp_path, plan, **options)


def test_example_compares_both_cohorts_and_removes_temporary_runs(tmp_path):
    pytest.importorskip("scipy")
    script = Path("examples/model_review.py").resolve()

    def command(*args):
        return subprocess.check_output(
            [sys.executable, str(script), *args],
            cwd=tmp_path,
            env={**os.environ, "TMPDIR": str(tmp_path)},
            text=True,
        )

    report = Report.model_validate_json(command("--json"))
    assert command() == report.text() + "\n"
    development, validation = report.cohorts
    assert (development.split, validation.split) == ("development", "validation")
    assert development.effect < 0 < validation.effect
    assert report.recommendation == "withheld"
    assert (report.kept_lookahead, report.candidate_lookahead, report.control) == (0, 1, "mean")
    for cohort in report.cohorts:
        assert (cohort.sources, cohort.comparisons) == (2, 6)
        assert all(row.control is not None for row in cohort.rows)
    assert not list(tmp_path.iterdir())
