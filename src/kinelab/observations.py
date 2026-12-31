from math import isfinite
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .observed_motion import MetricDeclaration
from .pairing import Coverage, Digest, Identifier, compare


class _ObservationModel(
    BaseModel, extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
):
    pass


class MetricDefinition(MetricDeclaration, hide_input_in_errors=True):
    definition_sha256: Digest


class PlannedMetric(MetricDefinition):
    baseline_run_id: Identifier


class Measurement(MetricDefinition):
    window_id: Identifier
    value: FiniteFloat


class ObservationPlan(_ObservationModel):
    project: Identifier
    plan_sha256: Digest
    coverage: Coverage
    metrics: tuple[PlannedMetric, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_metric_ids(self) -> Self:
        if len({metric.metric_id for metric in self.metrics}) != len(self.metrics):
            raise ValueError("duplicate_metric_id")
        return self


class ObservationRun(_ObservationModel):
    run_id: Identifier
    project: Identifier
    plan_sha256: Digest
    coverage: Coverage
    rows: tuple[Measurement, ...]


class PairedDelta(MetricDefinition):
    window_id: Identifier
    baseline_run_id: Identifier
    baseline: FiniteFloat
    candidate: FiniteFloat
    delta: FiniteFloat


class PairedObservations(_ObservationModel):
    status: Literal["matched"] = "matched"
    deltas: tuple[PairedDelta, ...]


BlockCode = Literal[
    "duplicate_run_id",
    "baseline_run_mismatch",
    "project_mismatch",
    "plan_mismatch",
    "coverage_mismatch",
    "unexpected_measurement",
    "duplicate_measurement",
    "metric_definition_mismatch",
    "unit_mismatch",
    "missing_measurement",
    "nonfinite_delta",
]


class BlockedObservations(_ObservationModel):
    status: Literal["blocked"] = "blocked"
    code: BlockCode


class _Blocked(ValueError):
    def __init__(self, code: BlockCode):
        super().__init__(code)
        self.code = code


def _index_rows(
    run: ObservationRun, metrics: dict[str, PlannedMetric], windows: frozenset[str]
) -> dict[tuple[str, str], float]:
    values: dict[tuple[str, str], float] = {}
    for row in run.rows:
        metric = metrics.get(row.metric_id)
        key = (row.metric_id, row.window_id)
        if metric is None or row.window_id not in windows:
            raise _Blocked("unexpected_measurement")
        if key in values:
            raise _Blocked("duplicate_measurement")
        if row.definition_sha256 != metric.definition_sha256:
            raise _Blocked("metric_definition_mismatch")
        if row.unit != metric.unit:
            raise _Blocked("unit_mismatch")
        values[key] = row.value
    return values


def compare_observations(
    plan: ObservationPlan, baselines: tuple[ObservationRun, ...], candidate: ObservationRun
) -> PairedObservations | BlockedObservations:
    """Compare exactly the measurements declared by the frozen plan."""
    baseline_ids = {run.run_id for run in baselines}
    if len(baseline_ids) != len(baselines) or candidate.run_id in baseline_ids:
        return BlockedObservations(code="duplicate_run_id")

    metrics = {metric.metric_id: metric for metric in plan.metrics}
    if baseline_ids != {metric.baseline_run_id for metric in plan.metrics}:
        return BlockedObservations(code="baseline_run_mismatch")

    runs = (*baselines, candidate)
    if any(run.project != plan.project for run in runs):
        return BlockedObservations(code="project_mismatch")
    if any(run.plan_sha256 != plan.plan_sha256 for run in runs):
        return BlockedObservations(code="plan_mismatch")
    if any(
        compare(plan.coverage, baseline.coverage, candidate.coverage).status != "matched"
        for baseline in baselines
    ):
        return BlockedObservations(code="coverage_mismatch")

    windows = plan.coverage.windows
    try:
        baseline_values = {run.run_id: _index_rows(run, metrics, windows) for run in baselines}
        candidate_values = _index_rows(candidate, metrics, windows)
    except _Blocked as exc:
        return BlockedObservations(code=exc.code)
    if len(candidate_values) != len(metrics) * len(windows):
        return BlockedObservations(code="missing_measurement")

    deltas: list[PairedDelta] = []
    for key in sorted(candidate_values):
        metric_id, window_id = key
        metric = metrics[metric_id]
        baseline_value = baseline_values[metric.baseline_run_id].get(key)
        if baseline_value is None:
            return BlockedObservations(code="missing_measurement")
        candidate_value = candidate_values[key]
        delta = candidate_value - baseline_value
        if not isfinite(delta):
            return BlockedObservations(code="nonfinite_delta")
        deltas.append(
            PairedDelta(
                metric_id=metric_id,
                window_id=window_id,
                unit=metric.unit,
                definition_sha256=metric.definition_sha256,
                baseline_run_id=metric.baseline_run_id,
                baseline=baseline_value,
                candidate=candidate_value,
                delta=delta,
            )
        )
    return PairedObservations(deltas=tuple(deltas))
