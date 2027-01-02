import json
import os
from hashlib import sha256
from pathlib import Path
from subprocess import run

DEMO = Path(__file__).parents[1] / "examples" / "csv-preview"


def test_reuse_approved_profile_from_terminal(tmp_path):
    csv = b"clip,measure,frame,distance,units\n001,stride,3,75,cm\n"
    source = tmp_path / "secret-source.json"
    profile = tmp_path / "secret-profile.toml"
    config = json.loads((DEMO / "policy.json").read_bytes())

    def approve():
        config["sources"][0]["sha256"] = sha256(csv).hexdigest()
        source.write_text(json.dumps(config))

    def check(code, expected=2):
        cmd = [
            "kinelab",
            "preview-csv",
            "--policy",
            str(source),
            "--source",
            "measurements",
            "--split",
            "demo",
            "--profile",
            str(profile),
            "--profile-sha256",
            digest,
        ]

        def call(*args):
            r = run(
                [*cmd, *args],
                input=csv,
                capture_output=True,
                check=False,
                env={**os.environ, "COLUMNS": "40", "NO_COLOR": "1"},
            )
            assert r.returncode == expected and not r.stderr
            text = r.stdout.decode()
            assert all(word not in text for word in ("stride", "secret", str(tmp_path)))
            return text

        result = json.loads(call("--json"))
        assert result["code"] == code
        assert " ".join(call().split()) == result["message"]
        return result

    approve()
    digest = "0" * 64
    check("unavailable_mapping")
    profile.write_bytes((DEMO / "distance.toml").read_bytes())
    check("stale_mapping")
    digest = sha256(profile.read_bytes()).hexdigest()
    result = check("mapping_preview", 0)
    assert result["rows"] == 1 and result["unit"] == "m"
    assert result["profile_sha256"] == digest
    assert "1 row" in result["message"] and "1 rows" not in result["message"]
    csv = csv.replace(b",cm", b",mm")
    check("stale_input")
    approve()
    assert check("unit_mismatch")["row"] == 2
    valid = csv
    csv = valid.replace(b",mm", b",cm") + b"002,stride,6,8\xff,cm\n"
    approve()
    error = check("invalid_encoding")
    assert (error["row"], error["field"]) == (3, "value")
    assert "UTF-8" in error["next_step"] and "approve" in error["next_step"]
    csv = valid.replace(b"clip", b"name")
    approve()
    check("schema_changed")
    assert sha256(profile.read_bytes()).hexdigest() == digest
