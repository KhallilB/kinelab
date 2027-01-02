import subprocess
import sys
from pathlib import Path

import pytest


def test_chat_example_checks_the_current_stop_without_manual_arguments(tmp_path):
    pytest.importorskip("mcp")
    example = Path(__file__).parents[1] / "examples" / "ask_review.py"
    result = subprocess.run(
        [sys.executable, str(example)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for line in (
        "Was the stop included?",
        "frame 8",
        "partial",
        "Baseline missed 0",
        "Candidate missed 1",
        "1 extra",
        "Coverage alone cannot establish motion quality.",
        "Check for missing or extra intervals",
    ):
        assert line in result.stdout
    assert "turn_ref" not in result.stdout and not list(tmp_path.iterdir())


@pytest.mark.parametrize("sample", ["timing", "missing"])
def test_follow_up_traces_each_change_without_promoting_a_gap(tmp_path, sample):
    pytest.importorskip("mcp")
    example = Path(__file__).parents[1] / "examples" / "ask_review.py"
    result = subprocess.run(
        [sys.executable, str(example), sample],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=tmp_path,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    text = result.stdout
    assert "frame 8" in text and "timing-v1" in text
    assert "scored offset 0 s" in text
    assert "Delay" in text and "2 min to 0 min" in text
    assert "Arrival" in text and "turn_ref" not in text
    if sample == "timing":
        assert "3 min to 2 min" in text
        assert "-2 min" in text and "lower" in text and "improved" in text
        assert "-1 min" in text and "higher" in text and "worsened" in text
    else:
        assert "missing" in text and "blocked" in text
        assert "improved" not in text and "worsened" not in text
    assert not list(tmp_path.iterdir())


def test_follow_up_keeps_the_suggested_cause_out_of_the_measurements(tmp_path):
    pytest.importorskip("mcp")
    example = Path(__file__).parents[1] / "examples" / "ask_review.py"
    result = subprocess.run(
        [sys.executable, str(example), "follow-up"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=tmp_path,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    evidence, label, suggestion = result.stdout.partition("Unverified suggestion")
    assert "frame 8" in evidence and "timing-v1" in evidence
    assert "3 min to 2 min" in evidence and "-1 min" in evidence
    assert "Cause unknown" in evidence and "original recording" in evidence
    assert label and "The recording caused the change." in suggestion
    assert "The recording caused" not in evidence and "turn_ref" not in result.stdout
    assert not list(tmp_path.iterdir())
