import json
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "decision.py"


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
def test_one_result_across_terminal_and_table(tmp_path, case):
    data = json.loads(output(tmp_path, case, "--json"))
    text = output(tmp_path, case)
    page = output(tmp_path, case, "--html")
    assert data["decision"] in text and data["decision"] in page
    assert data["next_step"] in text and data["next_step"] in page
    assert data["status"] == ("review" if case == "complete" else "blocked")
    assert page.index("@kb.ui/css") < page.index("examples/kinelab.css")
    if case == "unverified":
        assert "improved" not in text + page
        return
    assert '<table class="kb-table"' in page
    assert "<details" in page and data["first_window"] in page
    for row in data["rows"]:
        assert row["metric_id"] in page and row["change"] in page
        assert row["label"] in text and row["unit"] in text
    if case == "missing":
        for value in ("0 min", "missing", "unchanged"):
            assert value in page and value in text
        assert "improved" not in page + text
    assert not list(tmp_path.iterdir())
