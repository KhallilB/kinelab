"""Check trusted adapter observations for one recording interval."""

from collections import Counter
from typing import Literal, Self, get_args

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .observed_motion import MetricUnit
from .pairing import Identifier

Family = Literal["floor", "reprojection", "recovery", "clearance"]
Reason = Literal["passed", "missing", "failed", "unit_mismatch"]


class _QualityInput(
    BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
):
    pass


class _Quantity(_QualityInput):
    family: Family
    unit: Literal[MetricUnit, "px", "frame"]
    value: int | FiniteFloat


class Reading(_Quantity):
    actor: Identifier


class Limit(_Quantity):
    direction: Literal["minimum", "maximum"]


class _Interval(_QualityInput):
    """Frame ranges include the start and exclude the end."""

    start_frame: int
    end_frame: int

    @model_validator(mode="after")
    def positive_duration(self) -> Self:
        if self.end_frame <= self.start_frame:
            raise ValueError("invalid_interval")
        return self


class Visibility(_Interval):
    actor: Identifier
    visible: bool


class QualityPlan(_Interval):
    actors: tuple[Identifier, ...] = Field(min_length=1)
    max_hidden_frames: int = Field(ge=0)
    limits: tuple[Limit, ...]

    @model_validator(mode="after")
    def complete_plan(self) -> Self:
        if len(set(self.actors)) != len(self.actors):
            raise ValueError("duplicate_actor")
        families = {rule.family for rule in self.limits}
        if len(families) != len(self.limits) or families != set(get_args(Family)):
            raise ValueError("invalid_quality_limits")
        return self


class FamilyCoverage(BaseModel, frozen=True):
    """Observed counts include failed readings and incompatible units."""

    required: int
    observed: int
    missing: int
    failed: int
    unit_mismatch: int


class QualityResult(BaseModel, frozen=True):
    status: Literal["passed", "blocked"]
    families: dict[str, FamilyCoverage]


def _visibility(plan: QualityPlan, spans: list[Visibility]) -> Reason:
    cursor = plan.start_frame
    hidden = longest = 0
    incomplete = False
    for span in sorted(spans, key=lambda item: item.start_frame):
        if span.start_frame < cursor or span.end_frame > plan.end_frame:
            raise ValueError("invalid_visibility_range")
        if span.start_frame != cursor:
            incomplete = True
        hidden = 0 if span.visible else hidden + span.end_frame - span.start_frame
        longest = max(longest, hidden)
        cursor = span.end_frame
    if incomplete or cursor != plan.end_frame:
        return "missing"
    return "failed" if longest > plan.max_hidden_frames else "passed"


def _compare(rule: Limit, reading: Reading | None) -> Reason:
    if reading is None:
        return "missing"
    if reading.unit != rule.unit:
        return "unit_mismatch"
    if rule.direction == "minimum":
        return "failed" if reading.value < rule.value else "passed"
    return "failed" if reading.value > rule.value else "passed"


def check_quality(
    plan: QualityPlan, visibility: tuple[Visibility, ...], readings: tuple[Reading, ...]
) -> QualityResult:
    """Each actor contributes one outcome per family across the entire interval."""
    spans: dict[str, list[Visibility]] = {actor: [] for actor in plan.actors}
    for span in visibility:
        if span.actor not in spans:
            raise ValueError("unexpected_actor")
        spans[span.actor].append(span)

    values = {}
    for item in readings:
        key = (item.actor, item.family)
        if item.actor not in spans:
            raise ValueError("unexpected_actor")
        if key in values:
            raise ValueError("duplicate_reading")
        values[key] = item

    counts = {"visibility": Counter(_visibility(plan, items) for items in spans.values())}
    for rule in plan.limits:
        counts[rule.family] = Counter(
            _compare(rule, values.get((actor, rule.family))) for actor in plan.actors
        )

    required = len(plan.actors)
    families = {
        family: FamilyCoverage(
            required=required,
            observed=required - reasons["missing"],
            missing=reasons["missing"],
            failed=reasons["failed"],
            unit_mismatch=reasons["unit_mismatch"],
        )
        for family, reasons in counts.items()
    }
    passed = all(reasons["passed"] == required for reasons in counts.values())
    return QualityResult(status="passed" if passed else "blocked", families=families)
