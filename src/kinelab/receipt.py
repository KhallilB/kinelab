"""Record exact run evidence and resolve it under an approved project root."""

import json
import tomllib
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from .pairing import Coverage, Identifier
from .snapshot import Snapshot, SnapshotError, verify
from .workspace import Key


class ReceiptError(ValueError):
    """The receipt cannot resolve to complete evidence."""


class _ReceiptModel(
    BaseModel, extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
):
    pass


class Artifact(Snapshot, hide_input_in_errors=True):
    id: Identifier
    path: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")

    def snapshot(self) -> Snapshot:
        return Snapshot(path=self.path, size=self.size, sha256=self.sha256)


class InvocationArgument(_ReceiptModel):
    option: Key
    artifact_id: Identifier


class Invocation(_ReceiptModel):
    entrypoint: Key
    arguments: tuple[InvocationArgument, ...]


class ModelAbsent(_ReceiptModel):
    kind: Literal["absent"]


class ModelPresent(_ReceiptModel):
    kind: Literal["present"]
    artifact: Artifact


class _RunReceipt(_ReceiptModel, serialize_by_alias=True):
    version: Literal["run-receipt-v1"] = Field(alias="schema")
    run_id: Identifier
    project: Key
    dataset: Artifact
    evaluator: Artifact
    code: Artifact
    policy: Artifact
    environment_lock: Artifact
    seed: int = Field(ge=0)
    invocation: Invocation
    inputs: tuple[Artifact, ...]
    outputs: tuple[Artifact, ...] = Field(min_length=1)
    plan: Artifact
    inventory: Artifact
    model: Annotated[ModelAbsent | ModelPresent, Field(discriminator="kind")]

    def artifacts(self) -> tuple[Artifact, ...]:
        model = (self.model.artifact,) if isinstance(self.model, ModelPresent) else ()
        return (
            self.dataset,
            self.evaluator,
            self.code,
            self.policy,
            self.environment_lock,
            self.plan,
            self.inventory,
            *self.inputs,
            *self.outputs,
            *model,
        )

    @model_validator(mode="after")
    def distinct_artifacts(self) -> Self:
        artifacts = self.artifacts()
        ids = {artifact.id for artifact in artifacts}
        paths = {artifact.path for artifact in artifacts}
        if len(ids) != len(artifacts) or len(paths) != len(artifacts):
            raise ValueError("duplicate_artifact")
        if any(argument.artifact_id not in ids for argument in self.invocation.arguments):
            raise ValueError("unlisted_artifact")
        return self


def _reject_duplicate_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ReceiptError("duplicate_field")
    return result


def parse_receipt(source: bytes | str) -> _RunReceipt:
    """Load the versioned statement from JSON."""
    try:
        json.loads(source, object_pairs_hook=_reject_duplicate_fields)
        return _RunReceipt.model_validate_json(source)
    except ReceiptError:
        raise
    except (ValueError, RecursionError):
        raise ReceiptError("invalid_receipt") from None


def _read_coverage(root: Path, artifact: Artifact) -> Coverage:
    try:
        data = (root / artifact.path).read_bytes()
    except OSError:
        raise SnapshotError("unavailable_input") from None
    if len(data) != artifact.size or sha256(data).hexdigest() != artifact.sha256:
        raise SnapshotError("stale_input")
    try:
        return Coverage.model_validate(tomllib.loads(data.decode("utf-8")))
    except (ValueError, RecursionError):
        raise ReceiptError("invalid_coverage_evidence") from None


def resolve_receipt(
    receipt: _RunReceipt, root: Path, *, approved_project: str
) -> tuple[Coverage, Coverage]:
    """Verify all snapshots and return the frozen plan and actual inventory."""
    if receipt.project != approved_project:
        raise ReceiptError("project_mismatch")
    for artifact in receipt.artifacts():
        verify(root, artifact.snapshot())
    plan = _read_coverage(root, receipt.plan)
    inventory = _read_coverage(root, receipt.inventory)
    if (
        inventory.dataset_sha256 != receipt.dataset.sha256
        or inventory.evaluator_sha256 != receipt.evaluator.sha256
    ):
        raise ReceiptError("inventory_mismatch")
    return plan, inventory
