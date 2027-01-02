import json
import subprocess
import sys
from runpy import run_path

import pytest

script = "examples/character_choices.py"


def test_signed_reversal_is_present_in_original_and_both_variations(tmp_path):
    demo = run_path(script)
    first = demo["evidence"]("first")
    assert first["reversals"] == {"original": 1, "turn": 1, "steady": 1}
    assert first["positions_cm"]["original"] == (-1, 2, -2)
    assert demo["evidence"]("last")["reversals"] == {"original": 0, "turn": 1, "steady": 0}
    for name in ("turn", "steady"):
        comparison = demo["book"](tmp_path, name).source()
        first_entry, first_exit, last_entry, _ = comparison.transitions
        assert first_entry.citation.samples == last_entry.citation.samples == (0, 1)
        assert first_entry.citation.ticks == (10, 11)
        assert last_entry.citation.ticks == (20, 21)
        assert (first_entry.original, first_exit.original) == (3, 4)


@pytest.mark.parametrize("points", [(1, None, 3), (1, 2), ()])
def test_partial_positions_cannot_report_zero_reversals(points):
    assert run_path(script)["reversals"](points) is None


def test_human_choice_reopens_in_a_fresh_process_under_the_same_variant(tmp_path):
    def run(*args, variant="turn", status=0):
        result = subprocess.run(
            [sys.executable, script, str(tmp_path), variant, *args],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == status, result.stderr
        return json.loads(result.stdout)

    assert run()["first"]["ticks"] == [10, 11, 12]
    assert run("--history") == []
    assert run("--history") == []
    target = ("--recording", "last", "--side", "exit")
    first = (*target, "--save", "Revise", "--note", "Check the stop", "--after", "empty")
    second = (*target, "--save", "Keep", "--note", "Timing looks right")
    saved = run(*first)
    assert run(*second, "--after", "empty", status=1) == {"code": "stale_decision"}
    assert run(*first) == saved
    assert saved["transition"]["citation"]["ticks"] == [21, 22]
    assert run("--open", saved["reference"]) == saved
    assert run("--history") == [saved]
    assert run("--history", variant="steady") == []
    next_item = run(*second, "--after", saved["reference"])
    assert next_item["previous"] == saved["reference"]
    assert run("--history") == [saved, next_item]


@pytest.mark.parametrize(
    "args",
    [
        ("--open", ""),
        ("--save", "Keep", "--recording", "first", "--side", "entry", "--note", "Check"),
        (
            "--sav",
            "Keep",
            "--after",
            "empty",
            "--recording",
            "first",
            "--side",
            "entry",
            "--note",
            "Check",
        ),
    ],
)
def test_empty_reference_or_abbreviated_save_never_succeeds(tmp_path, args):
    result = subprocess.run(
        [sys.executable, script, str(tmp_path), "turn", *args], capture_output=True, check=False
    )
    assert result.returncode != 0
    assert not list(tmp_path.rglob("*.json"))
