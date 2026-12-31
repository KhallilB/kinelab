import json
from pathlib import Path
from subprocess import run

import pytest
from pydantic import ValidationError

from kinelab.pairing import Coverage, compare

PLAN = {
    "schema": "coverage-v1",
    "split": "validation",
    "dataset_sha256": "a" * 64,
    "evaluator_sha256": "b" * 64,
    "windows": ["walk-1", "turn-2"],
}


def coverage(**changes):
    return Coverage.model_validate(PLAN | changes)


def test_order_is_irrelevant():
    result = compare(coverage(), coverage(windows=["turn-2", "walk-1"]), coverage())
    assert result.status == "matched"
    assert result.expected == 2


def test_identical_omissions_do_not_pass():
    partial = coverage(windows=["walk-1"])
    result = compare(coverage(), partial, partial)
    assert result.status == "blocked"
    assert result.baseline.missing == result.candidate.missing == 1


def test_swapped_window_is_not_a_match_even_with_equal_counts():
    result = compare(coverage(), coverage(), coverage(windows=["walk-1", "run-3"]))
    assert result.status == "blocked"
    assert result.candidate.missing == result.candidate.unexpected == 1


@pytest.mark.parametrize("field", ["dataset_sha256", "evaluator_sha256", "split"])
def test_different_context_blocks_comparison(field):
    result = compare(coverage(), coverage(**{field: "c" * 64}), coverage())
    assert result.status == "blocked"
    assert result.baseline.changed == (field,)


@pytest.mark.parametrize(
    "changes",
    [
        {"windows": []},
        {"windows": ["walk", "walk"]},
        {"windows": [" a"]},
        {"windows": [42]},
        {"windows": [""]},
        {"dataset_sha256": "deadbeef"},
        {"evaluator_sha256": "g" * 64},
        {"schema": "v2"},
        {"unknown": 1},
    ],
)
def test_bad_manifest_is_invalid(changes):
    with pytest.raises(ValidationError):
        coverage(**changes)


def test_cli_blocks_without_disclosing_input(tmp_path):
    plan = tmp_path / "plan.toml"
    candidate = tmp_path / "private.toml"
    context = "\n".join(f'{k} = "{v}"' for k, v in PLAN.items() if k != "windows")
    plan.write_text(context + '\nwindows = ["a", "b"]')
    candidate.write_text(context + '\nwindows = ["private-id"]')
    cmd = ["kinelab", "preflight", str(plan), str(plan), str(candidate), "--json"]
    blocked = run(cmd, check=False, capture_output=True, text=True)
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["candidate"]["missing"] == 2
    assert "private-id" not in blocked.stdout + blocked.stderr

    candidate.write_text('windows = ["private-id"]\nwindows = []')
    invalid = run(cmd, check=False, capture_output=True, text=True)
    assert invalid.returncode == 2
    assert json.loads(invalid.stdout) == {"status": "invalid", "input": "candidate"}
    assert "private" not in invalid.stdout + invalid.stderr


def test_blocked_comparison_explains_how_to_recover():
    demo = Path(__file__).parents[1] / "examples" / "locomotion-demo"
    result = run(
        [
            "kinelab",
            "preflight",
            demo / "plan.toml",
            demo / "baseline.toml",
            demo / "partial.toml",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "candidate: 1 missing" in result.stdout.lower()
    assert "restore" in result.stdout.lower()
    assert str(demo) not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("command", "role"), [("workspace", "workspace"), ("preflight", "plan")]
)
def test_deep_toml_returns_invalid_without_a_traceback(tmp_path, command, role):
    path = tmp_path / "deep.toml"
    path.write_text("items = " + "[" * 600 + "]" * 600)
    files = [path] if command == "workspace" else [path, path, path]
    result = run(
        ["kinelab", command, *files, "--json"], check=False, capture_output=True, text=True
    )
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"status": "invalid", "input": role}
    assert result.stderr == ""
