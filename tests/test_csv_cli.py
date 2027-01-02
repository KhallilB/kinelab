import json
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from subprocess import run
from types import SimpleNamespace

import pytest

from kinelab.cli import main

DEMO = Path(__file__).parents[1] / "examples" / "csv-preview"
DATA = b'interval_id,metric_id,value\n"secret",pace,\n'


def command(policy):
    return [
        "kinelab",
        "preview-csv",
        "--policy",
        str(policy),
        "--source",
        "measurements",
        "--split",
        "demo",
    ]


def catalog(**changes):
    return json.dumps(
        {
            "revision": "v1",
            "participants": ["actor"],
            "sources": [
                {
                    "id": "measurements",
                    "sha256": sha256(DATA).hexdigest(),
                    "purposes": ["preview"],
                    "participants": ["actor"],
                    "split": "demo",
                    "parents": [],
                }
                | changes
            ],
        }
    )


@pytest.mark.parametrize(
    "data, code",
    [(DATA, "missing_value"), (DATA.replace(b"pace,", b"pace,4"), "stale_input")],
)
def test_redirected_correction_matches_json(tmp_path, data, code):
    policy = tmp_path / "secret.json"
    policy.write_text(catalog())
    args = command(policy)
    text = run(args, check=False, input=data, capture_output=True)
    structured = run([*args, "--json"], check=False, input=data, capture_output=True)
    assert text.stderr == structured.stderr == b""
    assert text.returncode == structured.returncode == 2
    result = json.loads(structured.stdout)
    assert result["code"] == code
    assert "operator" in result["next_step"]
    assert "approve" in result["next_step"]
    assert result["next_step"] in result["message"]
    assert result["message"] == " ".join(text.stdout.decode().split())
    assert b"secret" not in text.stdout + structured.stdout


def invoke(tmp_path, monkeypatch, capsys, policy, stream):
    path = tmp_path / "secret.json"
    path.write_text(policy)
    stdin = None if stream is None else SimpleNamespace(buffer=stream)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "argv", [*command(path), "--json"])
    assert main() == 2
    output = capsys.readouterr()
    assert not output.err and "secret" not in output.out
    return json.loads(output.out)["code"]


@pytest.mark.parametrize(
    "policy",
    [
        catalog(purposes=["train"]),
        catalog(split="other"),
        catalog(parents=["ancestor"]),
        catalog().replace('"purposes":', '"purposes": [], "purposes":'),
        catalog(participants=["actor", "actor"]),
        catalog(extra="secret"),
        pytest.param(" " * (1024 * 1024) + catalog(), id="oversized"),
        "[]",
    ],
)
def test_denial_before_stdin(tmp_path, monkeypatch, capsys, policy):
    stream = BytesIO(DATA)
    invoke(tmp_path, monkeypatch, capsys, policy, stream)
    assert stream.tell() == 0


def test_policy_change_during_read_blocks_preview(tmp_path, monkeypatch, capsys):
    class ChangingStream(BytesIO):
        def read(self, size):
            (tmp_path / "secret.json").write_text(catalog(purposes=[]))
            return super().read(size)

    assert (
        invoke(tmp_path, monkeypatch, capsys, catalog(), ChangingStream(DATA)) == "stale_policy"
    )


@pytest.mark.parametrize(
    "data, approved, code",
    [
        (None, DATA, "unavailable_input"),
        (b"", DATA, "stale_input"),
        (b"", b"", "missing_header"),
    ],
)
def test_absent_and_empty_input_are_distinct(
    tmp_path, monkeypatch, capsys, data, approved, code
):
    stream = None if data is None else BytesIO(data)
    policy = catalog(sha256=sha256(approved).hexdigest())
    assert invoke(tmp_path, monkeypatch, capsys, policy, stream) == code


def test_oversized_input_is_not_read_to_end(tmp_path, monkeypatch, capsys):
    stream = BytesIO(b"x" * (8 * 1024 * 1024 + 2))
    assert invoke(tmp_path, monkeypatch, capsys, catalog(), stream) == "input_too_large"
    assert stream.tell() == 8 * 1024 * 1024 + 1


def test_demo_preserves_two_intervals():
    data = (DEMO / "measurements.csv").read_bytes()
    result = run(
        [*command(DEMO / "policy.json"), "--json"], check=False, input=data, capture_output=True
    )
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout)["sample_distinct_intervals"] == 2
