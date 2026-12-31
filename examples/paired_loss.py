"""Compare five synthetic windows from three independent sources."""

from kinelab.observations import Measurement, ObservationPlan, PlannedMetric
from kinelab.pairing import Coverage
from kinelab.regression import GroupedRun, MetricRule, RegressionPlan, check_regression

METRICS = tuple(
    PlannedMetric(
        metric_id=name, unit="m", definition_sha256=digest * 64, baseline_run_id="old"
    )
    for name, digest in (("error", "c"), ("reach", "d"))
)
RULES = tuple(
    MetricRule(
        metric_id=name,
        direction=direction,
        tolerance=1,
        minimum_support=3,
        decision="mean_loss",
    )
    for name, direction in (("error", "lower"), ("reach", "higher"))
)


def sample(groups, changes, rules=RULES):
    baseline = [i * 10 for i in range(len(groups))]
    candidate = [value + change for value, change in zip(baseline, changes, strict=True)]
    return readings(groups, baseline, candidate, rules)


def readings(groups, baseline, candidate, rules=RULES):
    mapping = tuple((f"w{i}", group) for i, group in enumerate(groups))
    coverage = Coverage(
        schema="coverage-v1",
        split="validation",
        dataset_sha256="a" * 64,
        evaluator_sha256="b" * 64,
        windows=[window for window, _ in mapping],
    )
    context = {"project": "demo", "plan_sha256": "e" * 64, "coverage": coverage}
    plan = RegressionPlan(
        observations=ObservationPlan(**context, metrics=METRICS),
        groups=mapping,
        rules=rules,
        seed=42,
    )

    def run(name, values):
        rows = tuple(
            Measurement(
                metric_id=metric.metric_id,
                unit=metric.unit,
                definition_sha256=metric.definition_sha256,
                window_id=window,
                value=values[i],
            )
            for i, (window, _) in enumerate(mapping)
            for metric in METRICS
        )
        return GroupedRun(**context, run_id=name, groups=mapping, rows=rows)

    return plan, (run("old", baseline),), run("new", candidate)


if __name__ == "__main__":
    result = check_regression(*sample("aaabc", [0, 1, 2, 4, 7]))
    print(result.model_dump_json(indent=2))
