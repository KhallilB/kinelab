"""Review decision rules and check an independently held approval before scoring."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, field_serializer, model_validator

from .observations import ObservationPlan, PlannedMetric
from .pairing import Coverage, Digest, Identifier
from .receipt import _reject_duplicate_fields, parse_receipt, resolve_receipt
from .workspace import Key

_CONTENT = r"[\p{L}\p{Nd}--\p{Default_Ignorable_Code_Point}]"
_TEXT = r"[^\p{C}\p{Zl}\p{Zp}]*"
_Statement = Annotated[str, Field(pattern=f"^{_TEXT}{_CONTENT}{_TEXT}$")]


class DecisionMetric(PlannedMetric):
    direction: Literal["increase", "decrease"]
    margin: str = Field(pattern=r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")


class DecisionPlan(ObservationPlan, serialize_by_alias=True):
    version: Literal["decision-plan-v1"] = Field(alias="schema")
    project: Key
    candidate_run_id: Identifier
    receipt_sha256: Digest
    policy_sha256: Digest
    approval_revision: Identifier
    hypothesis: _Statement
    falsifier: _Statement
    allowed_exclusions: tuple[Identifier, ...]
    metrics: tuple[DecisionMetric, ...] = Field(min_length=1)
    result: None

    @field_serializer("coverage")
    def serialize_cohort(self, coverage: Coverage) -> dict:
        return coverage.model_dump(by_alias=True) | {"windows": sorted(coverage.windows)}

    @model_validator(mode="after")
    def distinct_inputs(self) -> Self:
        if self.candidate_run_id in {metric.baseline_run_id for metric in self.metrics}:
            raise ValueError("candidate_is_baseline")
        if len(set(self.allowed_exclusions)) != len(self.allowed_exclusions):
            raise ValueError("duplicate_exclusion")
        return self

    @property
    def decision_sha256(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        return sha256(canonical.encode()).hexdigest()


def review_decision(source: bytes | str) -> DecisionPlan:
    """Return the proposed rules without granting permission to score."""
    json.loads(source, object_pairs_hook=_reject_duplicate_fields)
    return DecisionPlan.model_validate_json(source)


def verify_decision(
    source: bytes | str,
    *,
    approved_sha256: str,
    receipt_source: bytes,
    root: Path,
    approved_project: str,
    current_policy_sha256: str,
) -> DecisionPlan:
    """Use the current operator approval and policy from outside the draft."""
    plan = review_decision(source)
    if plan.decision_sha256 != approved_sha256:
        raise ValueError("approval_mismatch")
    if plan.policy_sha256 != current_policy_sha256:
        raise ValueError("policy_mismatch")
    if sha256(receipt_source).hexdigest() != plan.receipt_sha256:
        raise ValueError("receipt_mismatch")
    receipt = parse_receipt(receipt_source)
    if (
        receipt.run_id != plan.candidate_run_id
        or receipt.project != plan.project
        or receipt.policy.sha256 != plan.policy_sha256
        or receipt.plan.sha256 != plan.plan_sha256
    ):
        raise ValueError("receipt_mismatch")
    coverage, inventory = resolve_receipt(receipt, root, approved_project=approved_project)
    if coverage != plan.coverage or inventory != coverage:
        raise ValueError("receipt_mismatch")
    return plan
