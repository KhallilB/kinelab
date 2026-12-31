"""Read verified coverage summaries from an operator-selected comparison catalog."""

import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .pairing import Comparison, Coverage, Digest, compare
from .projects import Selection, resolve_project
from .receipt import ReceiptError, _RunReceipt, parse_receipt, resolve_receipt
from .snapshot import Snapshot, SnapshotError, capture, verify
from .workspace import Key

Status = Literal["matched", "blocked", "absent", "invalid", "stale", "denied"]
_Key = TypeAdapter(Key)
_Path = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._/-]+$", max_length=512)]
_CATALOG_LIMIT = 1024 * 1024
_RECEIPT_LIMIT = 4 * 1024 * 1024


class ComparisonSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", serialize_by_alias=True)

    version: Literal["comparison-summary-v1"] = Field("comparison-summary-v1", alias="schema")
    status: Status
    code: str
    next_step: str
    coverage: Comparison | None = None


class _CatalogModel(BaseModel, extra="forbid", strict=True, hide_input_in_errors=True):
    pass


class _ReceiptPin(_CatalogModel):
    receipt: _Path
    sha256: Digest


class _Entry(_CatalogModel):
    project: Key
    registry: _Path
    baseline: _ReceiptPin
    candidate: _ReceiptPin


class _Catalog(_CatalogModel):
    version: Literal["comparison-catalog-v1"] = Field(alias="schema")
    comparisons: dict[Key, _Entry] = Field(max_length=256)


_REFUSALS: dict[str, tuple[Status, str]] = {
    "invalid_alias": ("invalid", "Use a valid comparison alias."),
    "alias_unknown": ("absent", "Select an alias from the approved catalog."),
    "catalog_unavailable": ("absent", "Restore the approved comparison catalog."),
    "invalid_catalog": ("invalid", "Check the approved comparison catalog."),
    "catalog_changed": ("stale", "Confirm the current comparison catalog and retry."),
    "project_denied": ("denied", "Ask the operator to check this project's coverage access."),
    "project_changed": ("denied", "Confirm the current project approval and retry."),
    "receipt_unavailable": ("absent", "Restore the saved receipt and retry."),
    "invalid_receipt": ("invalid", "Check that both receipts belong to the approved project."),
    "receipt_digest_mismatch": ("stale", "Restore the receipt with the approved digest."),
    "artifact_unavailable": ("absent", "Restore all files referenced by the receipts."),
    "artifact_changed": ("stale", "Restore the original evidence and retry."),
    "same_run": ("blocked", "Choose two different run IDs."),
    "plan_mismatch": ("blocked", "Use receipts that refer to the same frozen plan."),
}


class _Refusal(ValueError):
    pass


def _bounded_snapshot(root: Path, name: str, limit: int) -> Snapshot:
    path = PurePosixPath(name)
    if not path.parts or path.is_absolute() or ".." in path.parts or str(path) != name:
        raise SnapshotError("invalid_path")
    try:
        size = (root / path).lstat().st_size
    except OSError:
        raise SnapshotError("unavailable_input") from None
    if size > limit:
        raise SnapshotError("limit_exceeded")
    snapshot = capture(root, name)
    if snapshot.size > limit:
        raise SnapshotError("limit_exceeded")
    return snapshot


def _read(root: Path, name: str, limit: int) -> tuple[bytes, Snapshot]:
    snapshot = _bounded_snapshot(root, name, limit)
    try:
        with (root / name).open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        raise SnapshotError("unavailable_input") from None
    if len(data) != snapshot.size or sha256(data).hexdigest() != snapshot.sha256:
        raise SnapshotError("stale_input")
    return data, snapshot


def _entry(catalog: Path, alias: str) -> tuple[_Entry, Snapshot]:
    try:
        _Key.validate_python(alias, strict=True)
    except ValueError:
        raise _Refusal("invalid_alias") from None
    try:
        data, snapshot = _read(catalog.parent, catalog.name, _CATALOG_LIMIT)
    except SnapshotError as error:
        raise _Refusal(
            {
                "unavailable_input": "catalog_unavailable",
                "stale_input": "catalog_changed",
            }.get(str(error), "invalid_catalog")
        ) from None
    try:
        entries = _Catalog.model_validate(tomllib.loads(data.decode("utf-8"))).comparisons
    except (ValueError, RecursionError):
        raise _Refusal("invalid_catalog") from None
    if alias not in entries:
        raise _Refusal("alias_unknown")
    return entries[alias], snapshot


def _select(directory: Path, entry: _Entry) -> Selection:
    try:
        _bounded_snapshot(directory, entry.registry, _CATALOG_LIMIT)
        return resolve_project(
            directory / entry.registry, {"project": entry.project, "capability": "coverage"}
        )
    except (ValueError, PermissionError):
        raise _Refusal("project_denied") from None


def _receipt(root: Path, pin: _ReceiptPin) -> tuple[_RunReceipt, Snapshot]:
    if any(
        part.casefold().startswith(".staging-") for part in PurePosixPath(pin.receipt).parts
    ):
        raise _Refusal("invalid_receipt")
    try:
        data, snapshot = _read(root, pin.receipt, _RECEIPT_LIMIT)
    except SnapshotError as error:
        raise _Refusal(
            {
                "unavailable_input": "receipt_unavailable",
                "stale_input": "receipt_digest_mismatch",
            }.get(str(error), "invalid_receipt")
        ) from None
    if snapshot.sha256 != pin.sha256:
        raise _Refusal("receipt_digest_mismatch")
    return parse_receipt(data), snapshot


def _require_unchanged(root: Path, snapshot: Snapshot, limit: int, code: str) -> None:
    try:
        current = _bounded_snapshot(root, snapshot.path, limit)
    except SnapshotError:
        raise _Refusal(code) from None
    if current != snapshot:
        raise _Refusal(code)


def pin_comparison(
    catalog: Path, alias: str, *, review: tuple[Path, Selection] | None = None
) -> Callable[[], ComparisonSummary]:
    read = pin_comparison_evidence(catalog, alias, review=review)
    return lambda: read().summary


@dataclass(frozen=True)
class ComparisonEvidence:
    summary: ComparisonSummary
    receipts: tuple[_RunReceipt, _RunReceipt] | None = None
    plan: Coverage | None = None
    receipt_digests: tuple[str, str] | None = None


def pin_comparison_evidence(
    catalog: Path, alias: str, *, review: tuple[Path, Selection] | None = None
) -> Callable[[], ComparisonEvidence]:
    """A new grant or catalog requires a new connection."""
    try:
        entry, snapshot = _entry(catalog, alias)
        if review is not None:
            registry, binding = review
            if catalog.parent / entry.registry != registry or entry.project != binding.project:
                raise _Refusal("project_denied")
        selected = _select(catalog.parent, entry)
        if review is not None and selected != binding:
            raise _Refusal("project_changed")
    except _Refusal as error:
        if review is not None:
            raise PermissionError("unavailable") from None
        return partial(ComparisonEvidence, _refusal(str(error)))
    return partial(comparison_evidence, catalog, alias, pin=(snapshot, selected))


def _compare(
    catalog: Path, alias: str, pin: tuple[Snapshot, Selection] | None
) -> tuple[Comparison, _RunReceipt, _RunReceipt, Coverage, tuple[str, str]]:
    entry, catalog_snapshot = _entry(catalog, alias)
    if pin and catalog_snapshot != pin[0]:
        raise _Refusal("catalog_changed")
    selected = _select(catalog.parent, entry)
    if pin and selected != pin[1]:
        raise _Refusal("project_changed")
    root = selected.root

    baseline, baseline_snapshot = _receipt(root, entry.baseline)
    candidate, candidate_snapshot = _receipt(root, entry.candidate)
    plan, baseline_inventory = resolve_receipt(
        baseline, root, approved_project=selected.project
    )
    _, candidate_inventory = resolve_receipt(candidate, root, approved_project=selected.project)

    for receipt in (baseline, candidate):
        for artifact in receipt.artifacts():
            try:
                verify(root, artifact.snapshot())
            except SnapshotError:
                raise _Refusal("artifact_changed") from None
    for snapshot in (baseline_snapshot, candidate_snapshot):
        _require_unchanged(root, snapshot, _RECEIPT_LIMIT, "receipt_digest_mismatch")
    _require_unchanged(catalog.parent, catalog_snapshot, _CATALOG_LIMIT, "catalog_changed")
    if _select(catalog.parent, entry) != selected:
        raise _Refusal("project_changed")

    if baseline.run_id == candidate.run_id:
        raise _Refusal("same_run")
    if baseline.plan.sha256 != candidate.plan.sha256:
        raise _Refusal("plan_mismatch")
    result = compare(plan, baseline_inventory, candidate_inventory)
    digests = baseline_snapshot.sha256, candidate_snapshot.sha256
    return result, baseline, candidate, plan, digests


def comparison_summary(
    catalog: Path, alias: str, *, pin: tuple[Snapshot, Selection] | None = None
) -> ComparisonSummary:
    """Use host-supplied catalog and grants on stable local storage."""
    return comparison_evidence(catalog, alias, pin=pin).summary


def comparison_evidence(
    catalog: Path, alias: str, *, pin: tuple[Snapshot, Selection] | None = None
) -> ComparisonEvidence:
    """Keep verified local receipts out of public summary responses."""
    try:
        result, baseline, candidate, plan, digests = _compare(catalog, alias, pin)
    except _Refusal as error:
        code = str(error)
    except ReceiptError:
        code = "invalid_receipt"
    except SnapshotError as error:
        code = {
            "unavailable_input": "artifact_unavailable",
            "invalid_path": "invalid_receipt",
        }.get(str(error), "artifact_changed")
    else:
        if result.status == "matched":
            summary = ComparisonSummary(
                status="matched",
                code="coverage_matched",
                next_step="Review the motion separately. Coverage alone cannot establish quality.",
                coverage=result,
            )
        else:
            summary = ComparisonSummary(
                status="blocked",
                code="coverage_blocked",
                next_step="Check for missing or extra intervals and changed evidence against the frozen plan.",
                coverage=result,
            )

        return ComparisonEvidence(summary, (baseline, candidate), plan, digests)

    return ComparisonEvidence(_refusal(code))


def _refusal(code: str) -> ComparisonSummary:
    status, advice = _REFUSALS[code]
    return ComparisonSummary(status=status, code=code, next_step=advice)
