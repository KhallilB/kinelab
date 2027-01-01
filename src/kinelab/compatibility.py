"""Verify pinned receipts and rebuild a disposable view beside the evidence store."""

import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .pairing import Coverage
from .publication import PublicationError, _publish
from .receipt import _reject_duplicate_fields, _RunReceipt, parse_receipt, resolve_receipt
from .snapshot import SnapshotError
from .summary import _RECEIPT_LIMIT, _read, _ReceiptPin
from .workspace import Key

RECEIPT_SCHEMA = "run-receipt-v1"
VIEW_SCHEMA = "receipt-view-v1"
_RECOVER_VIEW = "Verify the original without a view. Rebuild in a new directory."


class CompatibilityError(ValueError):
    def __init__(self, code: str, next_step: str):
        super().__init__(code)
        self.next_step = next_step


def _check_schema(data: bytes, expected: str, kind: str) -> None:
    try:
        header = json.loads(data, object_pairs_hook=_reject_duplicate_fields)
        if not isinstance(header, dict) or not isinstance(header.get("schema"), str):
            raise TypeError
    except (TypeError, ValueError, RecursionError):
        advice = (
            _RECOVER_VIEW
            if kind == "view"
            else "Restore the original receipt and verify its digest."
        )
        raise CompatibilityError(f"invalid_{kind}", advice) from None
    if header["schema"] != expected:
        advice = (
            _RECOVER_VIEW
            if kind == "view"
            else "Keep the original and use a reader that supports its schema."
        )
        raise CompatibilityError(f"unsupported_{kind}", advice)


@dataclass(frozen=True)
class VerifiedRecord:
    sha256: str
    receipt: _RunReceipt
    plan: Coverage
    inventory: Coverage

    def view(self) -> bytes:
        return json.dumps(
            {
                "schema": VIEW_SCHEMA,
                "project": self.receipt.project,
                "run_id": self.receipt.run_id,
                "receipt_sha256": self.sha256,
                "plan_sha256": self.receipt.plan.sha256,
                "inventory_sha256": self.receipt.inventory.sha256,
                "planned": len(self.plan.windows),
                "observed": len(self.inventory.windows),
                "coverage_equal": self.plan == self.inventory,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()


def _destination(root: Path, store: Path, digest: str) -> Path:
    try:
        # Case aliases on local volumes can evade lexical containment checks.
        directory = (store if store.exists() else store.parent).resolve(strict=True)
        if not store.is_symlink() and not any(
            root.samefile(parent) for parent in (directory, *directory.parents)
        ):
            return store / f"{digest}.json"
    except (OSError, RuntimeError):
        raise CompatibilityError("view_unavailable", _RECOVER_VIEW) from None
    raise CompatibilityError(
        "separate_store_required", "Choose a directory outside the original project."
    )


def _check_view(path: Path, expected: bytes) -> None:
    try:
        data, _ = _read(path.parent, path.name, _RECEIPT_LIMIT)
    except SnapshotError:
        raise CompatibilityError("view_unavailable", _RECOVER_VIEW) from None
    _check_schema(data, VIEW_SCHEMA, "view")
    if data != expected:
        raise CompatibilityError("view_mismatch", _RECOVER_VIEW)


class RecordPin(_ReceiptPin, frozen=True):
    """Use the original digest from the operator's approved catalog."""

    project: Key

    def verify(self, root: Path, *, store: Path | None = None) -> VerifiedRecord:
        """Omit the store to roll back to the finalized source alone."""
        try:
            if any(
                part.casefold().startswith(".staging-")
                for part in PurePosixPath(self.receipt).parts
            ):
                raise SnapshotError("invalid_path")
            data, snapshot = _read(root, self.receipt, _RECEIPT_LIMIT)
        except SnapshotError:
            raise CompatibilityError(
                "receipt_unavailable", "Restore the original receipt at its approved path."
            ) from None
        if snapshot.sha256 != self.sha256:
            raise CompatibilityError(
                "receipt_digest_mismatch",
                "Restore the original receipt with the approved digest.",
            )
        _check_schema(data, RECEIPT_SCHEMA, "receipt")
        try:
            receipt = parse_receipt(data)
            plan, inventory = resolve_receipt(receipt, root, approved_project=self.project)
        except ValueError:
            raise CompatibilityError(
                "invalid_evidence",
                "Check the approved project and restore the original evidence.",
            ) from None
        record = VerifiedRecord(snapshot.sha256, receipt, plan, inventory)
        if store is not None:
            _check_view(_destination(root, store, snapshot.sha256), record.view())
        return record

    def rebuild(self, root: Path, store: Path) -> Path:
        """Publish beside previous views without replacing them."""
        record = self.verify(root)
        path = _destination(root, store, record.sha256)
        data = record.view()
        try:
            _publish(path, data, conflict="view_exists")
        except PublicationError as error:
            if str(error) != "view_exists":
                raise CompatibilityError("view_unavailable", _RECOVER_VIEW) from None
        _check_view(path, data)
        return path
