import json
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

from kinelab.decision_view import observation_bytes
from kinelab.metric_parity import Basis, Fixture, check_parity
from kinelab.observations import Measurement, ObservationRun
from kinelab.receipt import parse_receipt, resolve_receipt
from kinelab.snapshot import capture
from kinelab.summary import pin_comparison_evidence

# Synthetic scorer exports for a fixed toe and a heel that moved 24 mm.
OUTPUTS = (
    ("toe", "near_still", "%", 100, 4, "higher"),
    ("heel", "drift", "mm", 24, 4, "lower"),
    ("plant", "contact", "%", 50, 4, "higher"),
    ("jump", "discontinuity", "mm", 1.245, 3, "lower"),
    ("flight", "contact", "%", None, 0, "higher"),
)


def sample(tmp_path, *, changes=None, values=None, start_kind=None):
    root = copytree(Path("examples/verified-run"), tmp_path / "sample")
    catalog = root / "comparisons.toml"
    text = catalog.read_text()
    pins = []
    fixtures = []
    for i, name in enumerate(("receipt.json", "candidate.json")):
        path = root / name
        source = path.read_bytes()
        data = json.loads(source)
        if start_kind:
            for key in ("plan", "inventory"):
                file = root / data[key]["path"]
                file.write_text(file.read_text().replace('["stop"]', '["start", "stop"]'))
                data[key].update(capture(root, file.name).model_dump())
        receipt = parse_receipt(json.dumps(data))
        coverage, _ = resolve_receipt(receipt, root, approved_project="movement")
        basis = []
        rows = []
        for metric, kind, unit, number, count, direction in OUTPUTS:
            if i and values:
                number = values.get(metric, number)
            rule = {
                "metric_id": metric,
                "kind": kind,
                "unit": unit,
                "window_id": "stop",
                "definition_sha256": sha256(metric.encode()).hexdigest(),
                "eligible": count,
                "denominator": "transitions" if metric == "jump" else "frames",
                "preferred": direction,
                "places": 2,
                "tolerance": "0.001",
            }
            if i and changes:
                rule.update(changes.get(metric, {}))
            item = Basis(**rule)
            basis.append(item)
            if number is not None:
                rows.append(
                    Measurement(
                        metric_id=metric,
                        window_id="stop",
                        definition_sha256=item.definition_sha256,
                        unit=item.unit,
                        value=number,
                    )
                )
        if start_kind:
            basis += [
                b.model_copy(
                    update={
                        "window_id": "start",
                        "kind": start_kind if b.metric_id == "toe" else b.kind,
                    }
                )
                for b in basis
            ]
            rows += [r.model_copy(update={"window_id": "start"}) for r in rows]
        run = ObservationRun(
            project="movement",
            plan_sha256=receipt.plan.sha256,
            coverage=coverage,
            run_id=receipt.run_id,
            rows=tuple(rows),
        )
        fixture = Fixture(run, tuple(basis))
        fixtures.append(fixture)
        data["outputs"] = []
        for key, raw in (
            ("observations", observation_bytes(run)),
            ("basis", fixture.basis_bytes()),
        ):
            file = f"{i}-{key}.json"
            (root / file).write_bytes(raw)
            data["outputs"].append({"id": key, **capture(root, file).model_dump()})
        path.write_text(json.dumps(data))
        pins.append(sha256(path.read_bytes()).hexdigest())
        text = text.replace(sha256(source).hexdigest(), pins[-1])
    catalog.write_text(text)
    return {
        "reference": fixtures[0],
        "imported": fixtures[1],
        "read": pin_comparison_evidence(catalog, "stop"),
        "approved_receipts": tuple(pins),
    }


def test_still_toe_is_only_a_proxy_with_separate_heel_and_contact_evidence(tmp_path):
    result = check_parity(**sample(tmp_path))
    assert result.status == "matched"
    cells = {c.reference.metric_id: c for c in result.cells}
    toe = cells["toe"]
    assert toe.label == "Near-still motion proxy"
    assert "cannot verify physical support" in toe.limitation
    assert (toe.imported_value, toe.reference.unit, toe.reference.preferred) == (
        100,
        "%",
        "higher",
    )
    heel = cells["heel"]
    assert (heel.imported_value, heel.reference.unit, heel.reference.preferred) == (
        24,
        "mm",
        "lower",
    )
    assert cells["plant"].imported_value == 50
    assert cells["flight"].status == "inapplicable"
    assert cells["flight"].imported_value is None


@pytest.mark.parametrize("value,status", [(1.246, "matched"), (1.2439, "different")])
def test_tolerance_uses_unrounded_values_at_boundary(tmp_path, value, status):
    result = check_parity(**sample(tmp_path, values={"jump": value}))
    row = next(c for c in result.cells if c.reference.metric_id == "jump")
    assert row.status == status and result.status == status
    assert row.reference_display == "1.24"
    assert row.imported_display == ("1.25" if status == "matched" else "1.24")
    assert row.reference.eligible == 3


@pytest.mark.parametrize(
    "field,change",
    [
        ("eligible", 5),
        ("denominator", "ticks"),
        ("unit", "cm"),
        ("preferred", "higher"),
        ("places", 3),
        ("tolerance", "1"),
        ("kind", "contact"),
    ],
)
def test_changed_basis_is_not_a_value_change(tmp_path, field, change):
    result = check_parity(**sample(tmp_path, changes={"heel": {field: change}}))
    assert result.status == "different"
    row = next(c for c in result.cells if c.reference.metric_id == "heel")
    assert row.status == "basis_mismatch" and row.fields == (field,)
    assert row.reference.eligible == 4 and getattr(row.imported, field) == change


@pytest.mark.parametrize("values", [{"flight": 0}, {"toe": None}])
def test_missing_is_never_zero(tmp_path, values):
    result = check_parity(**sample(tmp_path, values=values))
    assert result.status == "blocked" and not result.cells


@pytest.mark.parametrize("change", ["approval", "saved", "basis", "reading"])
def test_unapproved_or_stale_evidence_is_withheld(tmp_path, change):
    args = sample(tmp_path)
    if change == "approval":
        args["approved_receipts"] = args["approved_receipts"][::-1]
    elif change == "saved":
        (tmp_path / "sample" / "0-basis.json").write_bytes(b"{}")
    else:
        f = args["imported"]
        args["imported"] = (
            Fixture(f.run, f.basis[:-1])
            if change == "basis"
            else Fixture(args["reference"].run, f.basis)
        )
    result = check_parity(**args)
    assert result.status == "blocked" and not result.cells


def test_rounding_mode_changes_display_without_a_value_change(tmp_path):
    result = check_parity(**sample(tmp_path, changes={"jump": {"rounding": "half_up"}}))
    row = next(c for c in result.cells if c.reference.metric_id == "jump")
    assert row.status == "basis_mismatch" and row.fields == ("rounding",)
    assert row.reference_display == "1.24" and row.imported_display == "1.25"


def test_empty_interval_is_inapplicable(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "OUTPUTS", OUTPUTS[-1:])
    result = check_parity(**sample(tmp_path))
    assert result.status == "inapplicable" and result.code == "no_eligible_samples"


def test_authorization_changes_during_comparison(tmp_path):
    args = sample(tmp_path)
    read = args["read"]

    def revoke():
        evidence = read()
        (tmp_path / "sample" / "projects.toml").write_bytes(b"")
        return evidence

    args["read"] = revoke
    result = check_parity(**args)
    assert result.code == "comparison_changed" and not result.cells


@pytest.mark.parametrize("kind", ["near_still", "contact"])
def test_same_definition_cannot_turn_a_proxy_into_contact_across_windows(tmp_path, kind):
    result = check_parity(**sample(tmp_path, start_kind=kind))
    if kind == "contact":
        assert (
            result.status == "blocked" and result.code == "invalid_basis" and not result.cells
        )
    else:
        assert result.status == "matched"
        assert [c.label for c in result.cells if c.reference.metric_id == "toe"] == [
            "Near-still motion proxy"
        ] * 2


def test_equivalent_tolerance_keeps_producer_precision(tmp_path):
    result = check_parity(
        **sample(tmp_path, changes={"jump": {"tolerance": "0.0010"}}, values={"jump": 1.246})
    )
    assert result.status == "matched"
    row = next(c for c in result.cells if c.reference.metric_id == "jump")
    assert not row.fields and row.imported.tolerance == "0.0010"
