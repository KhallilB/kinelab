import os
from pathlib import Path
from subprocess import run

import pytest


@pytest.mark.parametrize(
    "name, code, reason, action",
    [
        ("partial.toml", 1, "candidate: 1 missing", "restore"),
        ("absent.toml", 2, "candidate", "path"),
        ("malformed.toml", 2, "candidate", "toml"),
    ],
)
def test_refusal_explains_recovery_in_a_narrow_terminal(tmp_path, name, code, reason, action):
    demo = Path(__file__).parents[2] / "examples" / "locomotion-demo"
    candidate = tmp_path / name
    if name == "partial.toml":
        candidate = demo / name
    elif name == "malformed.toml":
        candidate.write_text('windows = ["private-id"')
    result = run(
        ["kinelab", "preflight", demo / "plan.toml", demo / "baseline.toml", candidate],
        env={**os.environ, "COLUMNS": "40"},
        input="",
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == code
    assert result.stderr == ""
    text = result.stdout.lower()
    assert reason in text and action in text
    assert "unchanged" in text and "\x1b" not in text
    assert str(candidate) not in result.stdout and "private-id" not in text
    assert max(map(len, text.splitlines())) <= 40
