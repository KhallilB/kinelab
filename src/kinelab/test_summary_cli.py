import csv
import json
import os
import tomllib
from pathlib import Path
from shutil import copytree
from subprocess import run

import pytest

DEMO = Path(__file__).parents[2] / "examples" / "verified-run"


@pytest.mark.parametrize(
    "name, status, code, exit_code",
    [
        ("stop", "matched", "coverage_matched", 0),
        ("partial", "blocked", "coverage_blocked", 1),
        ("stale", "stale", "receipt_digest_mismatch", 1),
        ("hidden-source", "absent", "alias_unknown", 2),
        ("denied", "denied", "project_denied", 2),
    ],
)
def test_summary_text_matches_json(tmp_path, name, status, code, exit_code):
    sample = copytree(DEMO, tmp_path / "hidden-root")
    catalog = sample / "comparisons.toml"
    if name == "denied":
        name = "stop"
        (sample / "projects.toml").write_text(
            'schema = "projects-v1"\n[projects.hidden]\nroot = "."\n'
            'capabilities = []\npolicy_version = "hidden"\n'
        )

    def call(*options):
        result = run(
            ["kinelab", "summary", name, "--catalog", str(catalog), *options],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "COLUMNS": "40", "NO_COLOR": "1"},
        )
        assert result.stderr == ""
        assert result.returncode == exit_code
        assert all(
            secret not in result.stdout
            for secret in (
                "hidden",
                "stop-01",
                "movement",
                ".toml",
                ".csv",
                str(tmp_path),
                "\x1b",
            )
        )
        return result.stdout

    result = json.loads(call("--json"))
    assert result["schema"] == "comparison-summary-v1"
    assert (result["status"], result["code"]) == (status, code)
    text = call()
    assert max(map(len, text.splitlines())) <= 40
    normalized = " ".join(text.split())
    assert status in normalized.lower()
    assert code in normalized
    assert normalized.endswith(result["next_step"])
    if code == "coverage_blocked":
        assert result["coverage"]["candidate"]["missing"] == 1
        assert "Candidate: 1 missing" in normalized
    if code == "coverage_matched":
        assert result["coverage"]["expected"] == 1
        (sample / "result.csv").write_text("window,drift_mm\nstop,7\n")
        exit_code = 1
        stale = json.loads(call("--json"))
        assert stale["code"] == "artifact_changed"
        assert "coverage" not in stale


def test_sample_outputs_match_their_own_inventory():
    paths = set()
    for name in ("receipt", "candidate", "alternate"):
        receipt = json.loads((DEMO / f"{name}.json").read_bytes())
        inventory = DEMO / receipt["inventory"]["path"]
        output = DEMO / receipt["outputs"][0]["path"]
        assert paths.isdisjoint((inventory, output))
        paths.update((inventory, output))
        with output.open(newline="", encoding="utf-8") as rows:
            windows = [row["window"] for row in csv.DictReader(rows)]
        assert windows == tomllib.loads(inventory.read_text())["windows"]
