import pytest
from pydantic import ValidationError

from kinelab.observations import (
    Measurement,
    ObservationPlan,
    ObservationRun,
    PlannedMetric,
    compare_observations,
)
from kinelab.pairing import Coverage

COVERAGE = Coverage(
    schema="coverage-v1",
    split="validation",
    dataset_sha256="a" * 64,
    evaluator_sha256="b" * 64,
    windows=["stop-1", "stop-2"],
)
SPEED = PlannedMetric(
    metric_id="speed", unit="m/s", definition_sha256="c" * 64, baseline_run_id="original"
)
FORCE = PlannedMetric(
    metric_id="force", unit="N", definition_sha256="d" * 64, baseline_run_id="reference"
)
PLAN = ObservationPlan(
    project="demo", plan_sha256="e" * 64, coverage=COVERAGE, metrics=(SPEED, FORCE)
)


def row(metric, window_id, value):
    return Measurement(
        metric_id=metric.metric_id,
        unit=metric.unit,
        definition_sha256=metric.definition_sha256,
        window_id=window_id,
        value=value,
    )


def run(run_id, *rows, **changes):
    fields = {
        "project": PLAN.project,
        "plan_sha256": PLAN.plan_sha256,
        "coverage": COVERAGE,
        "run_id": run_id,
        "rows": rows,
    }
    return ObservationRun(**(fields | changes))


ORIGINAL = run("original", row(SPEED, "stop-1", 2.0), row(SPEED, "stop-2", 4.0))
REFERENCE = run("reference", row(FORCE, "stop-1", 8.0), row(FORCE, "stop-2", 5.0))
CANDIDATE = run(
    "candidate",
    row(SPEED, "stop-1", 2.5),
    row(SPEED, "stop-2", 3.0),
    row(FORCE, "stop-1", 6.0),
    row(FORCE, "stop-2", 8.0),
)


def test_both_runs_omitting_a_metric_cannot_hide_the_missing_pairs():
    result = compare_observations(
        PLAN, (ORIGINAL, run("reference")), run("candidate", *CANDIDATE.rows[:2])
    )

    assert result.status == "blocked"
    assert result.code == "missing_measurement"


@pytest.mark.parametrize("reverse", [False, True])
def test_pair_order_follows_metric_and_window_identity(reverse):
    baselines = (ORIGINAL, REFERENCE)
    candidate = CANDIDATE
    if reverse:
        baselines = tuple(
            run(baseline.run_id, *reversed(baseline.rows)) for baseline in reversed(baselines)
        )
        candidate = run(candidate.run_id, *reversed(candidate.rows))

    result = compare_observations(PLAN, baselines, candidate)

    assert result.status == "matched"
    assert [(d.metric_id, d.window_id, d.unit, d.delta) for d in result.deltas] == [
        ("force", "stop-1", "N", -2.0),
        ("force", "stop-2", "N", 3.0),
        ("speed", "stop-1", "m/s", 0.5),
        ("speed", "stop-2", "m/s", -1.0),
    ]


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        (CANDIDATE.rows + CANDIDATE.rows[:1], "duplicate_measurement"),
        (CANDIDATE.rows[1:], "missing_measurement"),
        (CANDIDATE.rows + (row(SPEED, "unplanned", 1.0),), "unexpected_measurement"),
        (
            (
                Measurement(
                    metric_id="speed",
                    definition_sha256="c" * 64,
                    unit="mm/s",
                    window_id="stop-1",
                    value=2.5,
                ),
            )
            + CANDIDATE.rows[1:],
            "unit_mismatch",
        ),
        (
            (
                Measurement(
                    metric_id="speed",
                    definition_sha256="f" * 64,
                    unit="m/s",
                    window_id="stop-1",
                    value=2.5,
                ),
            )
            + CANDIDATE.rows[1:],
            "metric_definition_mismatch",
        ),
    ],
)
def test_candidate_rows_must_match_frozen_measurements(rows, code):
    result = compare_observations(PLAN, (ORIGINAL, REFERENCE), run("candidate", *rows))

    assert result.status == "blocked"
    assert result.code == code


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"project": "another"}, "project_mismatch"),
        ({"plan_sha256": "f" * 64}, "plan_mismatch"),
        ({"coverage": COVERAGE.model_copy(update={"split": "test"})}, "coverage_mismatch"),
    ],
)
def test_run_context_must_match_plan(changes, code):
    candidate = run("candidate", *CANDIDATE.rows, **changes)

    result = compare_observations(PLAN, (ORIGINAL, REFERENCE), candidate)

    assert result.status == "blocked"
    assert result.code == code


def test_a_substitute_baseline_is_refused():
    result = compare_observations(
        PLAN, (run("substitute", *ORIGINAL.rows), REFERENCE), CANDIDATE
    )

    assert result.status == "blocked"
    assert result.code == "baseline_run_mismatch"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_row_cannot_hold_a_nonfinite_measurement(value):
    with pytest.raises(ValidationError):
        row(SPEED, "stop-1", value)


def test_finite_measurements_cannot_produce_an_infinite_delta():
    original = run("original", row(SPEED, "stop-1", -1e308), ORIGINAL.rows[1])
    candidate = run("candidate", row(SPEED, "stop-1", 1e308), *CANDIDATE.rows[1:])

    result = compare_observations(PLAN, (original, REFERENCE), candidate)

    assert result.status == "blocked"
    assert result.code == "nonfinite_delta"


@pytest.mark.parametrize(
    ("baselines", "candidate"),
    [
        ((ORIGINAL, REFERENCE, run("original", *CANDIDATE.rows[:2])), CANDIDATE),
        ((ORIGINAL, REFERENCE), run("original", *CANDIDATE.rows)),
    ],
)
def test_conflicting_run_ids_cannot_be_reused(baselines, candidate):
    result = compare_observations(PLAN, baselines, candidate)

    assert result.status == "blocked"
    assert result.code == "duplicate_run_id"


FULL_BASELINES = (
    run("original", *ORIGINAL.rows, row(FORCE, "stop-1", 90.0), row(FORCE, "stop-2", 91.0)),
    run("reference", *REFERENCE.rows, row(SPEED, "stop-1", 95.0), row(SPEED, "stop-2", 96.0)),
)


def test_full_baseline_exports_use_only_the_designated_run_for_each_metric():
    result = compare_observations(PLAN, FULL_BASELINES, CANDIDATE)

    assert result.status == "matched"
    assert [
        (d.metric_id, d.window_id, d.baseline_run_id, d.baseline) for d in result.deltas
    ] == [
        ("force", "stop-1", "reference", 8.0),
        ("force", "stop-2", "reference", 5.0),
        ("speed", "stop-1", "original", 2.0),
        ("speed", "stop-2", "original", 4.0),
    ]


def test_other_baseline_cannot_supply_a_missing_designated_measurement():
    original, reference = FULL_BASELINES
    incomplete = run("original", *original.rows[1:])

    result = compare_observations(PLAN, (incomplete, reference), CANDIDATE)

    assert result.status == "blocked"
    assert result.code == "missing_measurement"


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (FULL_BASELINES[0].rows[-1], "duplicate_measurement"),
        (row(FORCE, "unplanned", 91.0), "unexpected_measurement"),
        (
            Measurement(
                metric_id="force",
                definition_sha256="d" * 64,
                window_id="stop-2",
                unit="m",
                value=91.0,
            ),
            "unit_mismatch",
        ),
    ],
)
def test_unassigned_baseline_rows_are_still_validated(extra, code):
    original, reference = FULL_BASELINES
    original = run("original", *original.rows[:-1], extra, original.rows[-1])

    result = compare_observations(PLAN, (original, reference), CANDIDATE)

    assert result.status == "blocked"
    assert result.code == code
