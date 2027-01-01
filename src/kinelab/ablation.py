"""Disable one synthetic preprocessing step and measure both outputs in bytes."""

from collections.abc import Callable
from hashlib import sha256
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from .admission import Admission, AdmissionError, Inventory
from .execution import _measure
from .pairing import Digest, Identifier
from .preview import _require_approval

Factor = Literal["keep_lf", "keep_spaces"]


class _Record(
    BaseModel,
    frozen=True,
    strict=True,
    extra="forbid",
    hide_input_in_errors=True,
    revalidate_instances="always",
):
    pass


class Split(_Record):
    split: Identifier
    source: Identifier
    sha256: Digest


class Preprocessing(_Record):
    keep_lf: bool
    keep_spaces: bool

    def apply(self, data: bytes) -> bytes:
        if not self.keep_lf:
            data = data.replace(b"\n", b"")
        if not self.keep_spaces:
            data = data.replace(b" ", b"")
        return data


class AblationPlan(_Record):
    version: Literal["byte-ablation-v1"] = "byte-ablation-v1"
    project: Identifier
    revision: Identifier
    factor: Factor
    splits: tuple[Split, ...] = Field(min_length=1)
    baseline: Preprocessing
    removed: Preprocessing

    @model_validator(mode="after")
    def check_pair(self) -> Self:
        expected = self.baseline.model_copy(update={self.factor: False})
        if self.removed != expected or self.baseline == expected:
            raise ValueError("invalid_attribution")
        if len({item.split for item in self.splits}) != len(self.splits):
            raise ValueError("duplicate_split")
        if len({i.source for i in self.splits}) != len(self.splits) or len(
            {i.sha256 for i in self.splits}
        ) != len(self.splits):
            raise ValueError("duplicate_input")
        return self

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class AblationReceipt(_Record):
    version: Literal["byte-ablation-receipt-v1"] = "byte-ablation-receipt-v1"
    plan_sha256: Digest
    factor: Factor
    split: Identifier
    source_sha256: Digest
    baseline_sha256: Digest
    removed_sha256: Digest
    baseline_bytes: int = Field(ge=0)
    removed_bytes: int = Field(ge=0)
    effect_bytes: int

    @model_validator(mode="after")
    def check_effect(self) -> Self:
        if self.effect_bytes != self.removed_bytes - self.baseline_bytes:
            raise ValueError("invalid_effect")
        return self


def ablate(
    plan: AblationPlan,
    *,
    admission: Admission,
    reader: Callable[[str], bytes],
    is_approved: Callable[[str], bool],
) -> tuple[AblationReceipt, ...]:
    """The project host supplies its own admission gate and approves the exact plan."""
    plan = AblationPlan.model_validate(plan)
    key = plan.fingerprint

    def measure(inventory: Inventory, settings: Preprocessing) -> tuple[str, int]:
        _require_approval(key, is_approved)
        (source,) = admission.use(inventory, reader)
        data = settings.apply(source)
        _require_approval(key, is_approved)
        return sha256(data).hexdigest(), int(_measure(data))

    receipts = []
    inventories = []
    for item in plan.splits:
        _require_approval(key, is_approved)
        inventory = admission.approve((item.source,), "synthetic-measurement", item.split)
        if inventory.revision != plan.revision:
            raise AdmissionError("stale_policy")
        if next(s.sha256 for s in inventory.sources if s.id == item.source) != item.sha256:
            raise AdmissionError("stale_input")
        inventories.append(inventory)
        before, baseline = measure(inventory, plan.baseline)
        after, removed = measure(inventory, plan.removed)
        receipts.append(
            AblationReceipt(
                plan_sha256=key,
                factor=plan.factor,
                split=item.split,
                source_sha256=item.sha256,
                baseline_sha256=before,
                removed_sha256=after,
                baseline_bytes=baseline,
                removed_bytes=removed,
                effect_bytes=removed - baseline,
            )
        )
    for saved in inventories:
        _require_approval(key, is_approved)
        if admission.approve(saved.required, saved.purpose, saved.split) != saved:
            raise AdmissionError("stale_policy")
    _require_approval(key, is_approved)
    return tuple(receipts)
