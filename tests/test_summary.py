import json
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

from kinelab import summary
from kinelab.snapshot import capture

EXAMPLE = Path(__file__).parents[1] / "examples" / "verified-run"


@pytest.fixture
def evidence(tmp_path):
    root = copytree(EXAMPLE, tmp_path / "synthetic-root")
    registry = tmp_path / "approved.toml"
    registry.write_text(
        'schema = "projects-v1"\n[projects.movement]\n'
        'root = "synthetic-root"\npolicy_version = "demo-v1"\ncapabilities = ["coverage"]\n',
        encoding="utf-8",
    )
    return root, registry


def _artifact(root, path, artifact_id, content):
    (root / path).write_text(content, encoding="utf-8")
    return {"id": artifact_id, **capture(root, path).model_dump()}


def _catalog(evidence, *, change=None, baseline_name="baseline.json"):
    root, registry = evidence
    baseline = json.loads((root / "receipt.json").read_bytes())
    inventory = (root / "inventory.toml").read_text(encoding="utf-8")
    planned = inventory.replace('["stop"]', '["stop", "turn"]')
    baseline["plan"] = _artifact(root, "frozen.toml", "frozen", planned)
    baseline["inventory"] = _artifact(root, "baseline.toml", "baseline-inventory", planned)
    candidate = baseline | {"run_id": "synthetic-candidate-id"}
    if change == "missing":
        candidate["inventory"] = _artifact(
            root, "candidate.toml", "candidate-inventory", inventory
        )
    if change == "plan":
        candidate["plan"] = _artifact(root, "other.toml", "other-plan", "\n" + planned)
    if change == "same_run":
        candidate["run_id"] = baseline["run_id"]
    if change == "foreign":
        candidate["project"] = "other"
    pins = {}
    for name, receipt in ((baseline_name, baseline), ("candidate.json", candidate)):
        content = json.dumps(receipt).encode()
        (root / name).write_bytes(content)
        pins[name] = sha256(content).hexdigest()
    catalog = registry.parent / "comparisons.toml"
    catalog.write_text(
        'schema = "comparison-catalog-v1"\n'
        '[comparisons.demo]\nproject = "movement"\nregistry = "approved.toml"\n'
        f'[comparisons.demo.baseline]\nreceipt = "{baseline_name}"\n'
        f'sha256 = "{pins[baseline_name]}"\n'
        '[comparisons.demo.candidate]\nreceipt = "candidate.json"\n'
        f'sha256 = "{pins["candidate.json"]}"\n',
        encoding="utf-8",
    )
    return catalog


@pytest.mark.parametrize(
    ("change", "status", "missing"), [(None, "matched", 0), ("missing", "blocked", 1)]
)
def test_summary_releases_only_coverage_aggregates(evidence, change, status, missing):
    result = summary.comparison_summary(_catalog(evidence, change=change), "demo")

    assert result.status == status
    assert result.coverage.expected == 2
    assert result.coverage.baseline.missing == 0
    assert result.coverage.candidate.missing == missing
    output = result.model_dump_json()
    for private_value in (
        "synthetic-root",
        "candidate.json",
        "synthetic-candidate-id",
        "movement",
        "turn",
    ):
        assert private_value not in output


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ("plan", "blocked", "plan_mismatch"),
        ("same_run", "blocked", "same_run"),
        ("foreign", "invalid", "invalid_receipt"),
    ],
)
def test_incompatible_receipts_do_not_release_counts(evidence, change, status, code):
    result = summary.comparison_summary(_catalog(evidence, change=change), "demo")

    assert (result.status, result.code, result.coverage) == (status, code, None)


@pytest.mark.parametrize(
    ("problem", "status", "code"),
    [
        ("alias", "absent", "alias_unknown"),
        ("catalog", "invalid", "invalid_catalog"),
        ("large_catalog", "invalid", "invalid_catalog"),
        ("grant", "denied", "project_denied"),
        ("pin", "stale", "receipt_digest_mismatch"),
        ("missing", "absent", "receipt_unavailable"),
        ("symlink", "invalid", "invalid_receipt"),
        ("staged", "invalid", "invalid_receipt"),
        ("artifact", "stale", "artifact_changed"),
    ],
)
def test_refusals_withhold_coverage(evidence, problem, status, code):
    root, registry = evidence
    if problem == "staged":
        (root / ".staging-run").mkdir()
    catalog = _catalog(
        evidence,
        baseline_name=".staging-run/baseline.json" if problem == "staged" else "baseline.json",
    )
    alias = "unknown" if problem == "alias" else "demo"
    if problem == "catalog":
        catalog.write_text("bad catalog", encoding="utf-8")
    if problem == "large_catalog":
        catalog.write_bytes(catalog.read_bytes() + b"\n#" + b"x" * (1024 * 1024))
    if problem == "grant":
        registry.write_text(
            registry.read_text().replace('["coverage"]', "[]"), encoding="utf-8"
        )
    if problem == "pin":
        (root / "candidate.json").write_bytes(b"wrong bytes")
    if problem == "missing":
        (root / "candidate.json").unlink()
    if problem == "symlink":
        (root / "baseline.json").rename(root / "baseline-copy.json")
        (root / "baseline.json").symlink_to(root / "baseline-copy.json")
    if problem == "artifact":
        (root / "motion.csv").write_bytes(b"wrong bytes")

    result = summary.comparison_summary(catalog, alias)

    assert (result.status, result.code, result.coverage) == (status, code, None)


@pytest.mark.parametrize(
    ("changed", "status", "code"),
    [
        ("grant", "denied", "project_denied"),
        ("artifact", "stale", "artifact_changed"),
        ("catalog", "stale", "catalog_changed"),
    ],
)
def test_rechecks_evidence_and_current_grant_before_releasing_counts(
    evidence, monkeypatch, changed, status, code
):
    root, registry = evidence
    catalog = _catalog(evidence, change="missing")
    resolve = summary.resolve_receipt

    def change_after_candidate(receipt, *args, **kwargs):
        resolved = resolve(receipt, *args, **kwargs)
        if receipt.run_id == "synthetic-candidate-id":
            if changed == "grant":
                registry.write_text(
                    registry.read_text().replace('["coverage"]', "[]"), encoding="utf-8"
                )
            if changed == "artifact":
                (root / "baseline.toml").write_bytes(b"wrong bytes")
            if changed == "catalog":
                catalog.write_bytes(catalog.read_bytes() + b"\n")
        return resolved

    monkeypatch.setattr(summary, "resolve_receipt", change_after_candidate)

    result = summary.comparison_summary(catalog, "demo")

    assert (result.status, result.code, result.coverage) == (status, code, None)


def test_pinned_summary_cannot_follow_catalog_or_permission_changes(tmp_path):
    catalog = copytree(EXAMPLE, tmp_path / "sample") / "comparisons.toml"
    read = summary.pin_comparison(catalog, "stop")
    assert read().status == "matched"
    approved = catalog.read_bytes()
    catalog.write_bytes(approved + b"\n")
    assert read().code == "catalog_changed"
    catalog.write_bytes(approved)
    registry = catalog.with_name("projects.toml")
    original = registry.read_text()
    registry.write_text(original.replace("demo-v1", "demo-v2"))
    assert read().code == "project_changed"
    registry.write_text(original.replace('["coverage"]', "[]"))
    refused = summary.pin_comparison(catalog, "stop")
    registry.write_text(original)
    assert refused().code == "project_denied"
    assert summary.pin_comparison(catalog, "stop")().status == "matched"


@pytest.mark.parametrize(
    "separate,code", [(True, "project_changed"), (False, "artifact_changed")]
)
def test_pinned_read_withholds_counts_when_policy_changes(
    tmp_path, monkeypatch, separate, code
):
    root = copytree(EXAMPLE, tmp_path / "sample")
    catalog = root / "comparisons.toml"
    grant = root / "projects.toml"
    if separate:
        grant = root / "grant.toml"
        grant.write_bytes((root / "projects.toml").read_bytes())
        catalog.write_text(catalog.read_text().replace("projects.toml", "grant.toml"))
    read = summary.pin_comparison(catalog, "stop")
    assert read().status == "matched"
    resolve = summary.resolve_receipt

    def change_policy(*args, **kwargs):
        result = resolve(*args, **kwargs)
        grant.write_text(grant.read_text().replace("demo-v1", "demo-v2"))
        return result

    monkeypatch.setattr(summary, "resolve_receipt", change_policy)
    result = read()
    assert result.code == code
    assert result.coverage is None
