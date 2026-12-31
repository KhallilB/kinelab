from collections import defaultdict
from fractions import Fraction
from statistics import mean
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .observations import (
    BlockCode,
    ObservationPlan,
    ObservationRun,
    PlannedMetric,
    compare_observations,
)
from .pairing import Identifier

type Groups = tuple[tuple[Identifier, Identifier], ...]


class GroupedRun(ObservationRun):
    groups: Groups


class _Frozen(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    pass


class MetricRule(_Frozen):
    metric_id: Identifier
    direction: Literal["higher", "lower"]
    tolerance: FiniteFloat = Field(ge=0)
    minimum_support: int = Field(ge=2)
    decision: Literal["mean_loss"]


class RegressionPlan(_Frozen):
    observations: ObservationPlan
    groups: Groups
    rules: tuple[MetricRule, ...]
    seed: int = Field(ge=0)

    @model_validator(mode="after")
    def complete_family(self) -> Self:
        metrics = {metric.metric_id for metric in self.observations.metrics}
        if len(self.rules) != len(metrics) or {r.metric_id for r in self.rules} != metrics:
            raise ValueError("metric_family_mismatch")
        windows = self.observations.coverage.windows
        if len(self.groups) != len(windows) or dict(self.groups).keys() != windows:
            raise ValueError("group_mismatch")
        return self


class MetricResult(PlannedMetric):
    effect: FiniteFloat
    low: FiniteFloat | None
    high: FiniteFloat | None
    support: int
    status: Literal["regression", "within_tolerance", "insufficient"]


class RegressionResult(_Frozen):
    status: Literal["blocked", "within_tolerance", "insufficient"]
    code: (
        BlockCode
        | Literal["group_mismatch", "regression", "analysis_unavailable", "nonfinite_interval"]
        | None
    ) = None
    metrics: tuple[MetricResult, ...] = ()


def check_regression(
    plan: RegressionPlan, baselines: tuple[GroupedRun, ...], candidate: GroupedRun
) -> RegressionResult:
    paired = compare_observations(plan.observations, baselines, candidate)
    if paired.status == "blocked":
        return RegressionResult(status="blocked", code=paired.code)
    groups = dict(plan.groups)
    for run in (*baselines, candidate):
        if len(run.groups) != len(groups) or dict(run.groups) != groups:
            return RegressionResult(status="blocked", code="group_mismatch")

    definitions = {m.metric_id: m for m in plan.observations.metrics}
    samples = {metric_id: defaultdict(list) for metric_id in definitions}
    for pair in paired.deltas:
        # Rounding the subtraction can move an exact tie across the tolerance.
        delta = Fraction(pair.candidate) - Fraction(pair.baseline)
        samples[pair.metric_id][groups[pair.window_id]].append(delta)

    try:
        metrics = tuple(
            _evaluate(definitions[rule.metric_id], rule, samples[rule.metric_id], plan.seed)
            for rule in plan.rules
        )
    except ImportError:
        return RegressionResult(status="blocked", code="analysis_unavailable")
    except FloatingPointError:
        return RegressionResult(status="blocked", code="nonfinite_interval")
    statuses = {metric.status for metric in metrics}
    if "regression" in statuses:
        return RegressionResult(status="blocked", code="regression", metrics=metrics)
    status = "insufficient" if "insufficient" in statuses else "within_tolerance"
    return RegressionResult(status=status, metrics=metrics)


def _evaluate(
    metric: PlannedMetric, rule: MetricRule, groups: dict[str, list[Fraction]], seed: int
) -> MetricResult:
    deltas = [mean(groups[group]) for group in sorted(groups)]
    effect = mean(deltas)
    low = high = None
    status = "insufficient"
    if len(deltas) >= rule.minimum_support:
        low, high = _interval([float(delta) for delta in deltas], seed)
        loss = effect if rule.direction == "lower" else -effect
        status = "regression" if loss > rule.tolerance else "within_tolerance"
    return MetricResult(
        **metric.model_dump(),
        effect=float(effect),
        low=low,
        high=high,
        support=len(deltas),
        status=status,
    )


def _interval(deltas: list[float], seed: int) -> tuple[float, float]:
    import numpy as np
    from scipy.stats import bootstrap

    # Resampling paired differences keeps each source intact.
    with np.errstate(over="raise", invalid="raise"):
        return bootstrap(
            (deltas,), np.mean, method="percentile", confidence_level=0.95, rng=seed, batch=128
        ).confidence_interval
