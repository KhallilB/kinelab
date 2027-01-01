"""Compare approved producer values with imported observations without scoring motion."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal
from fractions import Fraction
from hashlib import sha256
from typing import Literal

from pydantic import Field

from .decision_view import observation_bytes
from .observations import MetricDefinition, ObservationRun, PlannedMetric, _index_rows
from .pairing import Coverage, Identifier
from .receipt import _RunReceipt
from .summary import ComparisonEvidence


class Basis(MetricDefinition):
    window_id: Identifier
    kind: Literal["near_still", "drift", "contact", "discontinuity"]
    preferred: Literal["higher", "lower"]
    eligible: int = Field(ge=0)
    denominator: Identifier
    places: int = Field(ge=0, le=18)
    tolerance: str = Field(pattern=r"^[0-9]+([.][0-9]+)?$", max_length=64)
    rounding: Literal["half_even", "half_up"] = "half_even"


@dataclass(frozen=True)
class Fixture:
    run: ObservationRun
    basis: tuple[Basis, ...]

    def basis_bytes(self) -> bytes:
        return json.dumps(
            {"schema": "metric-basis-v1", "rows": [b.model_dump() for b in self.basis]},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()


@dataclass(frozen=True)
class Cell:
    reference: Basis
    imported: Basis
    reference_value: float | None
    imported_value: float | None
    reference_display: str | None
    imported_display: str | None
    fields: tuple[str, ...]
    status: Literal["matched", "different", "basis_mismatch", "inapplicable"]
    label: str
    limitation: str


@dataclass(frozen=True)
class Result:
    status: Literal["matched", "different", "blocked", "inapplicable"]
    code: str
    cells: tuple[Cell, ...] = ()


def _index(fixture: Fixture, receipt: _RunReceipt, coverage: Coverage):
    run = fixture.run
    outputs = {a.id: a.sha256 for a in receipt.outputs}
    if (
        run.project != receipt.project
        or run.run_id != receipt.run_id
        or run.plan_sha256 != receipt.plan.sha256
        or run.coverage != coverage
        or receipt.dataset.sha256 != coverage.dataset_sha256
        or receipt.evaluator.sha256 != coverage.evaluator_sha256
        or outputs.get("observations") != sha256(observation_bytes(run)).hexdigest()
        or outputs.get("basis") != sha256(fixture.basis_bytes()).hexdigest()
    ):
        raise ValueError("unbound_fixture")
    basis = {(b.metric_id, b.window_id): b for b in fixture.basis}
    metrics = {}
    kinds = {}
    for b in fixture.basis:
        definition = PlannedMetric(
            metric_id=b.metric_id,
            definition_sha256=b.definition_sha256,
            unit=b.unit,
            baseline_run_id=run.run_id,
        )
        if (
            metrics.setdefault(b.metric_id, definition) != definition
            or kinds.setdefault(b.definition_sha256, b.kind) != b.kind
            or b.window_id not in coverage.windows
        ):
            raise ValueError("invalid_basis")
    if (
        not basis
        or len(basis) != len(fixture.basis)
        or len(basis) != len(metrics) * len(coverage.windows)
    ):
        raise ValueError("invalid_basis")
    readings = _index_rows(run, metrics, coverage.windows)
    if readings.keys() != {k for k, b in basis.items() if b.eligible}:
        raise ValueError("eligibility_mismatch")
    return {k: (b, readings.get(k)) for k, b in basis.items()}


def _display(value: float | None, basis: Basis) -> str | None:
    if value is None:
        return None
    rounding = ROUND_HALF_EVEN if basis.rounding == "half_even" else ROUND_HALF_UP
    context = Context(prec=330, rounding=rounding)
    return format(context.quantize(Decimal(str(value)), Decimal(f"1e-{basis.places}")), "f")


def _compare(a: Basis, x: float | None, b: Basis, y: float | None) -> Cell:
    fields = tuple(
        field
        for field, before in a
        if before != getattr(b, field)
        and (field != "tolerance" or Decimal(a.tolerance) != Decimal(b.tolerance))
    )
    if fields:
        status = "basis_mismatch"
    elif x is None or y is None:
        status = "inapplicable"
    elif abs(Fraction(str(x)) - Fraction(str(y))) <= Fraction(a.tolerance):
        status = "matched"
    else:
        status = "different"
    proxy = "near_still" in (a.kind, b.kind)
    return Cell(
        a,
        b,
        x,
        y,
        _display(x, a),
        _display(y, b),
        fields,
        status,
        "Near-still motion proxy" if proxy else a.kind.capitalize(),
        "Near-still motion cannot verify physical support."
        if proxy
        else "Agreement checks the import only.",
    )


def check_parity(
    *,
    reference: Fixture,
    imported: Fixture,
    read: Callable[[], ComparisonEvidence],
    approved_receipts: tuple[str, str],
) -> Result:
    evidence = read()
    if (
        evidence.summary.status != "matched"
        or evidence.receipt_digests != approved_receipts
        or not evidence.receipts
        or not evidence.plan
    ):
        return Result("blocked", "unapproved_comparison")
    try:
        before = _index(reference, evidence.receipts[0], evidence.plan)
        after = _index(imported, evidence.receipts[1], evidence.plan)
    except ValueError as error:
        return Result("blocked", str(error))
    if before.keys() != after.keys():
        return Result("blocked", "metric_set_mismatch")
    cells = tuple(_compare(*before[key], *after[key]) for key in sorted(before))
    if read() != evidence:
        return Result("blocked", "comparison_changed")
    if any(c.status in ("different", "basis_mismatch") for c in cells):
        return Result("different", "check_differences", cells)
    if all(c.status == "inapplicable" for c in cells):
        return Result("inapplicable", "no_eligible_samples", cells)
    return Result("matched", "import_matched", cells)
