import json
import os
import shlex
from hashlib import sha256
from pathlib import Path
from subprocess import run

EXAMPLES = Path(__file__).parents[2] / "examples" / "csv-preview"
CSV = (EXAMPLES / "distance.csv").read_bytes()
PROFILE = (EXAMPLES / "distance.toml").read_bytes()


def call(folder, *args, expected=0):
    def execute(*extra):
        result = run(
            ["kinelab", "ingest", *args, *extra],
            cwd=folder,
            env={**os.environ, "COLUMNS": "40", "NO_COLOR": "1"},
            input="",
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == expected and not result.stderr, result.stderr
        assert "secret" not in result.stdout and str(folder) not in result.stdout
        return result.stdout

    response = json.loads(execute("--json"))
    if "--apply" not in args:
        assert " ".join(execute().split()) == response["message"]
    return response


def test_first_preview_and_one_confirmation(tmp_path):
    preview = call(tmp_path, "--demo")
    assert preview["status"] == "preview" and not list(tmp_path.iterdir())
    token = preview["preview_sha256"]
    assert f"kinelab ingest --demo --apply {token}" in preview["next_step"]
    assert call(tmp_path, "--demo", "--apply", token)["code"] == "import_saved"
    assert call(tmp_path, "--demo", "--apply", token)["code"] == "already_saved"
    assert len(list(tmp_path.rglob("*.json"))) == 1


def test_no_demo_fallback_for_incomplete_or_mixed_inputs(tmp_path):
    for args in [(), ("--demo", "--source", "secret"), ("secret.csv",)]:
        assert call(tmp_path, *args, expected=2)["status"] == "invalid"
    assert not list(tmp_path.iterdir())


def test_restore_profile_and_keep_project_binding(tmp_path):
    def approve(profile):
        sources = []
        for key, data in [("data", CSV), ("map", profile)]:
            (tmp_path / key).write_bytes(data)
            sources.append(
                {
                    "id": key,
                    "purposes": ["import"],
                    "sha256": sha256(data).hexdigest(),
                    "participants": ["actor"],
                    "split": "test",
                    "parents": [],
                }
            )
        policy = {
            "project": "study",
            "revision": "v1",
            "participants": ["actor"],
            "sources": sources,
        }
        (tmp_path / "secret.json").write_text(json.dumps(policy))

    args = [
        "data",
        "--source",
        "data",
        "--profile",
        "map",
        "--mapping",
        "map",
        "--split",
        "test",
        "--policy",
        "secret.json",
        "--project",
    ]
    for key, code in [(b"timebase", "invalid_timebase"), (b"source_unit", "missing_unit")]:
        approve(b"\n".join(line for line in PROFILE.splitlines() if not line.startswith(key)))
        assert call(tmp_path, *args, "study", expected=2)["code"] == code
    approve(PROFILE)
    assert call(tmp_path, *args, "other", expected=2)["status"] == "invalid"
    approved = call(tmp_path, *args, "study")["preview_sha256"]
    approve(PROFILE.replace(b"60", b"30"))
    assert (
        call(tmp_path, *args, "study", "--apply", approved, expected=2)["code"]
        == "stale_preview"
    )
    assert not list(tmp_path.glob(".imports-*"))
    approve(PROFILE)
    assert call(tmp_path, *args, "study", "--apply", approved)["code"] == "import_saved"


def test_copy_demo_command_directly_at_narrow_width(tmp_path):
    preview = run(
        ["kinelab", "ingest", "--demo"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        env={**os.environ, "COLUMNS": "40"},
        text=True,
    )
    command = preview.stdout.splitlines()[-1]
    assert command.startswith("kinelab ingest --demo --apply ")
    saved = run(shlex.split(command), cwd=tmp_path, capture_output=True, text=True, check=True)
    assert "Import saved." in saved.stdout
    assert len(list(tmp_path.rglob("*.json"))) == 1
