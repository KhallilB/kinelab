import json
import os
import subprocess
from hashlib import sha256

import pytest

from kinelab.publication import publish_receipt
from kinelab.snapshot import capture


@pytest.fixture
def run(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    registry = tmp_path / "registry.toml"
    registry.write_text(
        """schema = "projects-v1"
[projects.locomotion]
root = "project"
policy_version = "v1"
capabilities = ["coverage"]

[projects.denied]
root = "project"
policy_version = "v1"
capabilities = []
""",
        encoding="utf-8",
    )

    def artifact(name, contents):
        (root / name).write_text(contents, encoding="utf-8")
        return {"id": name, **capture(root, name).model_dump()}

    dataset = artifact("dataset", "synthetic motions")
    evaluator = artifact("evaluator", "synthetic evaluator")
    coverage = (
        'schema = "coverage-v1"\n'
        'split = "test"\n'
        f'dataset_sha256 = "{dataset["sha256"]}"\n'
        f'evaluator_sha256 = "{evaluator["sha256"]}"\n'
        'windows = ["turn"]\n'
    )
    evidence = {
        "schema": "run-receipt-v1",
        "run_id": "turn-01",
        "project": "locomotion",
        "dataset": dataset,
        "evaluator": evaluator,
        "code": artifact("code", "synthetic code"),
        "policy": artifact("policy", "synthetic policy"),
        "environment_lock": artifact("environment", "synthetic lock"),
        "seed": 24,
        "invocation": {"entrypoint": "score", "arguments": []},
        "inputs": [],
        "outputs": [artifact("scores", "synthetic measurements")],
        "plan": artifact("plan", coverage),
        "inventory": artifact("inventory", coverage),
        "model": {"kind": "absent"},
    }
    store = root / "results"
    store.mkdir()
    receipt = publish_receipt(json.dumps(evidence), root, store, approved_project="locomotion")
    return registry, root, receipt.relative_to(root)


def invoke(run, *flags, receipt=None, project="locomotion"):
    registry, root, saved = run
    result = subprocess.run(
        [
            "kinelab",
            "verify",
            str(saved if receipt is None else receipt),
            "--registry",
            str(registry),
            "--project",
            project,
            *flags,
        ],
        cwd=root.parent,
        env={**os.environ, "COLUMNS": "42"},
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.stderr == ""
    assert str(root.parent) not in result.stdout
    assert "\x1b" not in result.stdout
    return result


def assert_decision(result, status, code, exit_code):
    assert result.returncode == exit_code
    assert json.loads(result.stdout) == {
        "schema": "receipt-verification-v1",
        "status": status,
        "code": code,
    }


def test_external_pin_detects_replacement_despite_matching_in_folder_digest(run):
    _, root, saved = run
    path = root / saved
    pin = sha256(path.read_bytes()).hexdigest()
    assert_decision(invoke(run, "--sha256", pin, "--json"), "verified", "digest_matched", 0)
    verified = invoke(run, "--sha256", pin)
    assert verified.returncode == 0
    assert verified.stdout.splitlines()[0] == "Receipt verified."

    replacement = json.loads(path.read_bytes()) | {"seed": 99}
    updated = json.dumps(replacement).encode("utf-8")
    path.write_bytes(updated)
    path.with_suffix(".sha256").write_text(sha256(updated).hexdigest(), encoding="utf-8")
    assert_decision(
        invoke(run, "--sha256", pin, "--json"), "stale", "receipt_digest_mismatch", 1
    )
    assert_decision(invoke(run, "--json"), "self_consistent", "external_digest_missing", 1)


def test_separately_pinned_digest_covers_serialization_bytes(run):
    _, root, saved = run
    path = root / saved
    original = path.read_bytes()
    reformatted = b"\n" + original
    path.write_bytes(reformatted)
    result = invoke(run, "--sha256", sha256(original).hexdigest(), "--json")
    assert_decision(result, "stale", "receipt_digest_mismatch", 1)
    result = invoke(run, "--sha256", sha256(reformatted).hexdigest(), "--json")
    assert_decision(result, "verified", "digest_matched", 0)


def test_changed_evidence_has_same_text_and_json_decision(run):
    _, root, saved = run
    pin = sha256((root / saved).read_bytes()).hexdigest()
    (root / "dataset").write_bytes(b"changed")
    result = invoke(run, "--sha256", pin)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "A referenced file changed."
    assert "Restore the original" in result.stdout
    assert all(len(line) <= 42 for line in result.stdout.splitlines())
    assert_decision(invoke(run, "--sha256", pin, "--json"), "stale", "artifact_changed", 1)


def test_missing_or_malformed_inputs_have_distinct_outcomes(run):
    _, root, saved = run
    assert_decision(
        invoke(run, "--json", receipt="absent.json"), "incomplete", "receipt_unavailable", 2
    )
    staged = saved.parent / ".staging-synthetic" / "receipt.json"
    (root / staged).parent.mkdir()
    (root / staged).write_bytes((root / saved).read_bytes())
    assert_decision(
        invoke(run, "--json", receipt=staged), "incomplete", "receipt_unavailable", 2
    )

    (root / "dataset").unlink()
    assert_decision(invoke(run, "--json"), "incomplete", "artifact_unavailable", 2)
    (root / saved).write_bytes(b'{"schema": "run-receipt-v1"')
    assert_decision(invoke(run, "--json"), "invalid", "invalid_receipt", 2)


def test_path_and_project_refusals_do_not_expose_receipt(run):
    registry, root, saved = run
    (root / "redirect.json").symlink_to(registry)
    for unsafe in ("../registry.toml", "redirect.json", root / saved):
        assert_decision(
            invoke(run, "--json", receipt=unsafe), "invalid", "invalid_receipt_path", 2
        )
    assert_decision(
        invoke(run, "--json", project="denied"), "invalid", "project_unavailable", 2
    )
    assert_decision(invoke(run, "--sha256", "main", "--json"), "invalid", "invalid_digest", 2)
