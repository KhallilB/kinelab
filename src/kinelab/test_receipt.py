import json
import subprocess
import sys
from copy import deepcopy

import pytest
from pydantic import ValidationError

from kinelab import receipt as receipt_module
from kinelab.receipt import ReceiptError, parse_receipt, resolve_receipt
from kinelab.snapshot import SnapshotError, capture


@pytest.fixture
def evidence(tmp_path):
    def artifact(artifact_id, content):
        path = f"{artifact_id}.toml"
        (tmp_path / path).write_text(content, encoding="utf-8")
        return {"id": artifact_id, **capture(tmp_path, path).model_dump()}

    dataset = artifact("dataset", "synthetic walk and stop")
    evaluator = artifact("evaluator", "synthetic contact evaluator")
    coverage = (
        'schema = "coverage-v1"\n'
        'split = "test"\n'
        f'dataset_sha256 = "{dataset["sha256"]}"\n'
        f'evaluator_sha256 = "{evaluator["sha256"]}"\n'
    )
    return {
        "schema": "run-receipt-v1",
        "run_id": "contact-test-01",
        "project": "locomotion",
        "dataset": dataset,
        "evaluator": evaluator,
        "code": artifact("code", "synthetic evaluator launcher"),
        "policy": artifact("policy", "synthetic contact policy"),
        "environment_lock": artifact("environment", "synthetic dependency lock"),
        "seed": 42,
        "invocation": {
            "entrypoint": "score-contact",
            "arguments": [
                {"option": "dataset", "artifact_id": "dataset"},
                {"option": "configuration", "artifact_id": "configuration"},
            ],
        },
        "inputs": [artifact("configuration", "synthetic configuration")],
        "outputs": [artifact("scores", "contact_score = 0.75")],
        "plan": artifact("plan", coverage + 'windows = ["walk", "stop"]\n'),
        "inventory": artifact("inventory", coverage + 'windows = ["walk"]\n'),
        "model": {"kind": "absent"},
    }


def test_fresh_process_resolves_receipt_with_partial_coverage(tmp_path, evidence):
    receipt = parse_receipt(json.dumps(evidence))
    path = tmp_path / "receipt.json"
    path.write_text(receipt.model_dump_json(), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """from pathlib import Path
import sys
from kinelab.pairing import compare
from kinelab.receipt import parse_receipt, resolve_receipt

path = Path(sys.argv[1])
receipt = parse_receipt(path.read_bytes())
plan, inventory = resolve_receipt(receipt, path.parent, approved_project="locomotion")
assert receipt.run_id == "contact-test-01"
assert plan.windows == {"walk", "stop"}
assert inventory.windows == {"walk"}
assert compare(plan, plan, inventory).status == "blocked"
""",
            str(path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_each_required_receipt_field_must_be_present(evidence):
    for field in evidence:
        partial = {key: value for key, value in evidence.items() if key != field}
        with pytest.raises(ReceiptError, match="^invalid_receipt$"):
            parse_receipt(json.dumps(partial))


def test_nested_evidence_cannot_be_partial(evidence):
    for key in ("id", "path", "size", "sha256"):
        incomplete = deepcopy(evidence)
        del incomplete["outputs"][0][key]
        with pytest.raises(ReceiptError, match="^invalid_receipt$"):
            parse_receipt(json.dumps(incomplete))
    for decision in (
        {},
        {"kind": "present"},
        {"kind": "absent", "artifact": evidence["dataset"]},
    ):
        with pytest.raises(ReceiptError, match="^invalid_receipt$"):
            parse_receipt(json.dumps(evidence | {"model": decision}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema", "run-receipt-v2"),
        ("schema", 1),
        ("seed", "42"),
        ("seed", True),
        ("outputs", []),
        ("model", None),
        ("invocation", {"entrypoint": "./evaluate", "arguments": []}),
        ("invocation", {"entrypoint": "evaluate", "arguments": [], "argv": ["--token"]}),
    ],
)
def test_receipt_refuses_unknown_versions_and_inexact_evidence(evidence, field, value):
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(json.dumps(evidence | {field: value}))


@pytest.mark.parametrize("role", ["dataset", "evaluator", "code", "policy", "environment_lock"])
@pytest.mark.parametrize("label", ["main", "latest", "1234abcd"])
def test_receipt_refuses_floating_or_abbreviated_revisions(evidence, role, label):
    evidence[role]["sha256"] = label
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(json.dumps(evidence))


@pytest.mark.parametrize("duplicate", ["id", "path"])
def test_repeated_artifact_identity_is_ambiguous(evidence, duplicate):
    evidence["outputs"][0][duplicate] = evidence["dataset"][duplicate]
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(json.dumps(evidence))


def test_receipt_refuses_duplicate_json_fields(evidence):
    ambiguous = json.dumps(evidence)[:-1] + ', "model": {"kind": "absent"}}'
    with pytest.raises(ReceiptError, match="duplicate_field"):
        parse_receipt(ambiguous)


def test_invocation_refers_to_declared_artifacts(evidence):
    evidence["invocation"]["arguments"][0]["artifact_id"] = "unlisted"
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(json.dumps(evidence))


def test_receipt_and_snapshots_are_immutable(evidence):
    receipt = parse_receipt(json.dumps(evidence))
    with pytest.raises(ValidationError):
        receipt.seed = 0
    with pytest.raises(ValidationError):
        receipt.outputs[0].sha256 = receipt.dataset.sha256
    assert isinstance(receipt.outputs, tuple)
    assert isinstance(receipt.invocation.arguments, tuple)


def test_requires_the_approved_project(tmp_path, evidence):
    receipt = parse_receipt(json.dumps(evidence))
    with pytest.raises(ReceiptError, match="project_mismatch"):
        resolve_receipt(receipt, tmp_path, approved_project="other-project")


def test_missing_or_changed_files_refuse_resolution(tmp_path, evidence):
    model_path = tmp_path / "model.bin"
    model_path.write_bytes(b"synthetic model")
    model = {"id": "weights", **capture(tmp_path, model_path.name).model_dump()}
    evidence["model"] = {"kind": "present", "artifact": model}
    receipt = parse_receipt(json.dumps(evidence))
    resolve_receipt(receipt, tmp_path, approved_project="locomotion")

    artifacts = [
        *(
            value
            for value in evidence.values()
            if isinstance(value, dict) and "sha256" in value
        ),
        *evidence["inputs"],
        *evidence["outputs"],
        model,
    ]
    for artifact in artifacts:
        path = tmp_path / artifact["path"]
        original = path.read_bytes()
        path.unlink()
        with pytest.raises(SnapshotError, match="unavailable_input"):
            resolve_receipt(receipt, tmp_path, approved_project="locomotion")
        path.write_bytes(original + b"x")
        with pytest.raises(SnapshotError, match="stale_input"):
            resolve_receipt(receipt, tmp_path, approved_project="locomotion")
        path.write_bytes(original)


def test_inventory_must_describe_receipted_run(tmp_path, evidence):
    path = tmp_path / evidence["inventory"]["path"]
    path.write_text(
        path.read_text(encoding="utf-8").replace(evidence["evaluator"]["sha256"], "0" * 64),
        encoding="utf-8",
    )
    evidence["inventory"].update(capture(tmp_path, path.name).model_dump())
    receipt = parse_receipt(json.dumps(evidence))
    with pytest.raises(ReceiptError, match="inventory_mismatch"):
        resolve_receipt(receipt, tmp_path, approved_project="locomotion")


def test_untrusted_json_has_no_public_unchecked_model_reader(evidence):
    conflicting = '{"outputs":[],"model":{"kind":"present"},' + json.dumps(evidence)[1:]
    with pytest.raises(ReceiptError, match="^duplicate_field$"):
        parse_receipt(conflicting)
    assert not hasattr(receipt_module, "RunReceipt")


@pytest.mark.parametrize(
    "extra",
    [
        {"model": {"kind": "synthetic private tag"}},
        {"synthetic-private-field": "synthetic private field value"},
    ],
)
def test_schema_refusal_has_a_bounded_error(evidence, extra):
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(json.dumps(evidence | extra))


def test_oversized_json_integer_has_a_bounded_error(evidence):
    source = json.dumps(evidence).replace('"seed": 42', '"seed": ' + "9" * 5000)
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        parse_receipt(source)


@pytest.mark.parametrize("role", ["plan", "inventory"])
def test_nested_coverage_has_a_bounded_error(tmp_path, evidence, role):
    path = tmp_path / evidence[role]["path"]
    path.write_text("windows = " + "[" * 600 + '"walk"' + "]" * 600, encoding="utf-8")
    evidence[role].update(capture(tmp_path, path.name).model_dump())
    receipt = parse_receipt(json.dumps(evidence))
    with pytest.raises(ReceiptError, match="^invalid_coverage_evidence$"):
        resolve_receipt(receipt, tmp_path, approved_project="locomotion")
