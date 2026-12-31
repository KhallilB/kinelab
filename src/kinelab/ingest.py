"""Trace mapped observations to admitted inputs without claiming an execution."""

from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .admission import Admission, AdmissionError, Inventory
from .mapping import Measurement, replay_mapping
from .pairing import Digest, Identifier
from .publication import PublicationError, _publish
from .workspace import Key


class _ImportModel(
    BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
):
    pass


class ImportRequest(_ImportModel, revalidate_instances="always"):
    project: Key
    source_id: Identifier
    mapping_id: Identifier
    engine_revision: Identifier | None = None


class SourceSnapshot(_ImportModel):
    id: Identifier
    size: int = Field(ge=0)
    sha256: Digest


class ImportedRow(_ImportModel):
    source_row: int = Field(ge=2)
    measurement: Measurement


class ImportReceipt(_ImportModel, serialize_by_alias=True):
    version: Literal["import-receipt-v1"] = Field(alias="schema")
    origin: Literal["imported_observation"]
    execution_status: Literal["unverified"]
    request: ImportRequest
    approval_revision: Identifier
    split: Identifier
    source: SourceSnapshot
    mapping_sha256: Digest
    schema_sha256: Digest
    rows: tuple[ImportedRow, ...] = Field(min_length=1)


def preview_import(
    request: ImportRequest,
    gate: Admission,
    inventory: Inventory,
    read: Callable[[str], bytes],
    *,
    approved_project: str,
) -> ImportReceipt:
    """Map inputs pinned by the host's current import approval."""
    request = ImportRequest.model_validate(request)
    if request.project != approved_project:
        raise AdmissionError("project_mismatch")
    if inventory.purpose != "import":
        raise AdmissionError("restricted_purpose")
    input_ids = {request.source_id, request.mapping_id}
    if (
        len(input_ids) != 2
        or len(inventory.required) != 2
        or input_ids != set(inventory.required)
    ):
        raise AdmissionError("invalid_import_inputs")
    inputs = dict(zip(inventory.required, gate.use(inventory, read), strict=True))
    approved = {source.id: source.sha256 for source in inventory.sources}
    source = inputs[request.source_id]
    table = replay_mapping(
        inputs[request.mapping_id], source, expected_sha256=approved[request.mapping_id]
    )
    return ImportReceipt(
        schema="import-receipt-v1",
        origin="imported_observation",
        execution_status="unverified",
        request=request,
        approval_revision=inventory.revision,
        split=inventory.split,
        source=SourceSnapshot(
            id=request.source_id, size=len(source), sha256=approved[request.source_id]
        ),
        mapping_sha256=table.mapping_sha256,
        schema_sha256=table.schema_sha256,
        rows=tuple(
            ImportedRow(source_row=number, measurement=row)
            for number, row in enumerate(table.rows, start=2)
        ),
    )


def publish_import(
    request: ImportRequest,
    preview: ImportReceipt,
    gate: Admission,
    inventory: Inventory,
    read: Callable[[str], bytes],
    store: Path,
    *,
    approved_project: str,
) -> Path:
    """Recheck approval and replay before committing the exact preview."""
    if preview.request.project != approved_project:
        raise AdmissionError("project_mismatch")
    receipt = preview_import(request, gate, inventory, read, approved_project=approved_project)
    if receipt != preview:
        raise PublicationError("stale_import")
    payload = _receipt_payload(receipt)
    destination = (
        store / f".imports-{receipt.request.project}" / f"{sha256(payload).hexdigest()}.json"
    )
    return _publish(destination, payload, conflict="import_exists")


def _receipt_payload(receipt: ImportReceipt) -> bytes:
    try:
        # Check fractions before Pydantic can substitute an unprintable value.
        for row in receipt.rows:
            str(row.measurement.seconds)
            str(row.measurement.value)
        payload = receipt.model_dump_json().encode("utf-8")
        restored = ImportReceipt.model_validate_json(payload)
    except (ValueError, RecursionError):
        raise PublicationError("invalid_import_receipt") from None
    if restored != receipt:
        raise PublicationError("invalid_import_receipt")
    return payload
