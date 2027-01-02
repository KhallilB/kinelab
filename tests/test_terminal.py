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
    demo = Path(__file__).parents[1] / "examples" / "locomotion-demo"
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


def test_workspace_review_label_fits_a_narrow_terminal(tmp_path):
    demo = Path(__file__).parents[1] / "examples" / "workspaces" / "layers.toml"
    label = "動作の確認" * 6
    workspace = tmp_path / "workspace.toml"
    workspace.write_text(demo.read_text().replace("Loop seam", label), encoding="utf-8")

    result = run(
        ["kinelab", "workspace", workspace],
        env={**os.environ, "COLUMNS": "40"},
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "ID: wrap" in result.stdout
    assert "".join(char for char in result.stdout if char in label) == label
    for line in result.stdout.splitlines():
        columns = len(line) + sum(char in label for char in line)
        assert columns <= 40
