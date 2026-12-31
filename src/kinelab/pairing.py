from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")]


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: Literal["coverage-v1"] = Field(alias="schema")
    split: Identifier
    dataset_sha256: Digest
    evaluator_sha256: Digest
    windows: frozenset[Identifier] = Field(min_length=1)

    @field_validator("windows", mode="before")
    @classmethod
    def distinct_windows(cls, value: object) -> frozenset[str]:
        if not isinstance(value, list) or not all(isinstance(w, str) for w in value):
            raise ValueError("expected an array of window IDs")
        unique = frozenset(value)
        if len(unique) != len(value):
            raise ValueError("duplicate window IDs")
        return unique


class Difference(BaseModel, frozen=True):
    missing: int
    unexpected: int
    changed: tuple[str, ...]


class Comparison(BaseModel, frozen=True):
    status: Literal["matched", "blocked"]
    expected: int
    baseline: Difference
    candidate: Difference


def _difference(plan: Coverage, actual: Coverage) -> Difference:
    context = ("split", "dataset_sha256", "evaluator_sha256")
    return Difference(
        missing=len(plan.windows - actual.windows),
        unexpected=len(actual.windows - plan.windows),
        changed=tuple(k for k in context if getattr(plan, k) != getattr(actual, k)),
    )


def compare(plan: Coverage, baseline: Coverage, candidate: Coverage) -> Comparison:
    return Comparison(
        status="matched" if plan == baseline == candidate else "blocked",
        expected=len(plan.windows),
        baseline=_difference(plan, baseline),
        candidate=_difference(plan, candidate),
    )
