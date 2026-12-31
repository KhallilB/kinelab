import subprocess
import sys
from pathlib import Path

import pytest


def test_chat_example_checks_the_current_stop_without_manual_arguments(tmp_path):
    pytest.importorskip("mcp")
    example = Path(__file__).parents[2] / "examples" / "ask_review.py"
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
