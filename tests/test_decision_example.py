import json
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "decision.py"


def output(folder, *args):
    result = subprocess.run(
        [sys.executable, str(EXAMPLE), *args],
        cwd=folder,
        check=False,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("case", ["complete", "missing", "unverified"])
def test_one_result_across_text_and_json(tmp_path, case):
    data = json.loads(output(tmp_path, case, "--json"))
    text = output(tmp_path, case)
    assert data["decision"] in text
    assert data["next_step"] in text
    assert data["status"] == ("review" if case == "complete" else "blocked")
    assert not list(tmp_path.iterdir())
    if case == "unverified":
        assert not data["rows"]
        assert "improved" not in text
        return
    assert data["first_window"] in text
    for row in data["rows"]:
        (line,) = (line for line in text.splitlines() if f"({row['metric_id']})" in line)
        assert row["label"] in line and f"{row['preferred']} preferred" in line
        for side in ("baseline", "candidate"):
            value = row[side]
            reading = "missing" if value is None else f"{value:g} {row['unit']}"
            assert f"{side} {reading} ·" in line
        if row["delta"] is not None:
            assert line.endswith(row["change"])
    if case == "missing":
        assert "improved" not in text
