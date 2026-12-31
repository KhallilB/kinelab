"""Check proposed table cells and figure inputs against a pinned run."""

import csv
import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from io import StringIO
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, Field, ValidationError, field_validator

from .pairing import Coverage, Digest, Identifier, compare
from .receipt import ReceiptError, _reject_duplicate_fields, parse_receipt, resolve_receipt
from .snapshot import SnapshotError
from .summary import _RECEIPT_LIMIT, _read

_LIMIT = 20


class _Record(
    BaseModel,
    revalidate_instances="always",
    strict=True,
    extra="forbid",
    frozen=True,
    hide_input_in_errors=True,
):
    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs) -> Self:
        try:
            json.loads(json_data, object_pairs_hook=_reject_duplicate_fields)
        except RecursionError:
            raise ValueError("invalid_json") from None
        return super().model_validate_json(json_data, **kwargs)


def _decimal(raw: object) -> Decimal:
    if not isinstance(raw, str) or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?", raw
    ):
        raise ValueError("invalid_decimal")
    try:
        return Decimal(raw)
    except InvalidOperation:
        raise ValueError("invalid_decimal") from None


class Claim(_Record):
    """Round the saved decimal half-even to the stated number of places."""

    target: Identifier
    window: Identifier
    metric: Identifier
    unit: Identifier
    cohort: Identifier
    places: int = Field(ge=0, le=18)
    value: Decimal = Field(allow_inf_nan=False)

    @field_validator("value", mode="before", json_schema_input_type=str)
    @classmethod
    def exact_value(cls, value: object) -> Decimal:
        if isinstance(value, Decimal):
            return value
        return _decimal(value)


class ClaimManifest(_Record):
    receipt: str = Field(pattern=r"^[A-Za-z0-9._/-]+$", max_length=512)
    output_id: Identifier
    claims: tuple[Claim, ...] = Field(min_length=1)

    @field_validator("claims")
    @classmethod
    def unique_targets(cls, claims: tuple[Claim, ...]) -> tuple[Claim, ...]:
        if len({claim.target for claim in claims}) != len(claims):
            raise ValueError("duplicate_target")
        return claims


class ReplayLinks(_Record):
    run_id: Identifier | None = None
    receipt_sha256: Digest | None = None
    code_sha256: Digest | None = None
    evaluator_sha256: Digest | None = None
    output_sha256: Digest | None = None


@dataclass(frozen=True)
class Mismatch:
    target: str
    field: str
    expected: str | Decimal
    run_id: str
    output_id: str
    window: str


@dataclass(frozen=True)
class Check:
    status: Literal["verified", "blocked"]
    code: str
    mismatches: tuple[Mismatch, ...] = ()
    truncated: bool = False
    links: tuple[str, ...] = ()


def check_claims(
    manifest: ClaimManifest, root: Path, *, approved_project: str, receipt_sha256: str
) -> Check:
    return _check(manifest, root, approved_project, receipt_sha256, None)


def check_replay(
    manifest: ClaimManifest,
    root: Path,
    *,
    approved_project: str,
    receipt_sha256: str,
    replay: ReplayLinks,
) -> Check:
    if not isinstance(replay, ReplayLinks):
        return Check("blocked", "invalid_replay", links=tuple(ReplayLinks.model_fields))
    return _check(manifest, root, approved_project, receipt_sha256, replay)


def _check(
    manifest: ClaimManifest, root: Path, project: str, pin: str, replay: ReplayLinks | None
) -> Check:
    try:
        manifest = ClaimManifest.model_validate(manifest)
    except ValidationError:
        return Check("blocked", "invalid_manifest")
    if any(
        part.casefold().startswith(".staging-")
        for part in PurePosixPath(manifest.receipt).parts
    ):
        return Check("blocked", "invalid_receipt")
    try:
        raw, snapshot = _read(root, manifest.receipt, _RECEIPT_LIMIT)
        if snapshot.sha256 != pin:
            return Check("blocked", "receipt_digest_mismatch")
        run = parse_receipt(raw)
        plan, inventory = resolve_receipt(run, root, approved_project=project)
        if compare(plan, inventory, inventory).status != "matched":
            return Check("blocked", "coverage_blocked")
        output = next((item for item in run.outputs if item.id == manifest.output_id), None)
        if output is None:
            return Check("blocked", "output_missing")
        data, actual = _read(root, output.path, 4 * 1024 * 1024)
        if actual != output.snapshot():
            return Check("blocked", "artifact_changed")
    except (ReceiptError, SnapshotError) as error:
        return Check("blocked", str(error))

    if replay is not None:
        expected = ReplayLinks(
            run_id=run.run_id,
            receipt_sha256=pin,
            code_sha256=run.code.sha256,
            evaluator_sha256=run.evaluator.sha256,
            output_sha256=output.sha256,
        )
        links = tuple(name for name, value in expected if getattr(replay, name) != value)
        if links:
            return Check("blocked", "replay_mismatch", links=links)
    try:
        result = _compare_cells(manifest, run.run_id, plan, data)
    except (csv.Error, ValueError, InvalidOperation):
        return Check("blocked", "invalid_output")
    if result is not None:
        return result
    return Check("verified", "replay_verified" if replay is not None else "claims_verified")


def _compare_cells(
    manifest: ClaimManifest, run_id: str, plan: Coverage, data: bytes
) -> Check | None:
    metric, unit, values = _read_values(data)
    if values.keys() != plan.windows:
        return Check("blocked", "output_coverage_mismatch")
    issues = []
    context = Context(prec=64, rounding=ROUND_HALF_EVEN)
    for claim in manifest.claims:
        if claim.window not in values:
            return Check("blocked", "window_missing")
        value = context.quantize(values[claim.window], Decimal(f"1e-{claim.places}"))
        fields = (("metric", metric), ("unit", unit), ("cohort", plan.split), ("value", value))
        for field, source in fields:
            if getattr(claim, field) == source:
                continue
            if len(issues) == _LIMIT:
                return Check("blocked", "claim_mismatch", tuple(issues), truncated=True)
            issues.append(
                Mismatch(claim.target, field, source, run_id, manifest.output_id, claim.window)
            )
    if issues:
        return Check("blocked", "claim_mismatch", tuple(issues))
    return None


def _read_values(data: bytes) -> tuple[str, str, dict[str, Decimal]]:
    """Read one window,metric_unit series from a saved result."""
    rows = csv.reader(StringIO(data.decode("utf-8"), newline=""), strict=True)
    key, column = next(rows, ())
    metric, unit = column.rsplit("_", 1)
    if key != "window" or not metric or not unit:
        raise ValueError
    values = {}
    for window, raw in rows:
        value = _decimal(raw)
        if window in values or not value.is_finite():
            raise ValueError
        values[window] = value
    return metric, unit, values
