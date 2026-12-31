from math import nextafter
from runpy import run_path

import pytest
from pydantic import ValidationError

from kinelab.regression import check_regression

example = run_path("examples/paired_loss.py")
sample, readings, RULES = example["sample"], example["readings"], example["RULES"]


@pytest.mark.parametrize(
    ("change", "error", "reach"),
    [
        (2, "regression", "within_tolerance"),
        (-2, "within_tolerance", "regression"),
        (1, "within_tolerance", "within_tolerance"),
        (-1, "within_tolerance", "within_tolerance"),
    ],
)
def test_any_loss_beyond_tolerance_blocks_even_when_another_metric_improves(
    change, error, reach
):
    pytest.importorskip("scipy")
    result = check_regression(*sample("abc", [change] * 3))

    assert [metric.status for metric in result.metrics] == [error, reach]
    assert [(m.effect, m.low, m.high) for m in result.metrics] == [(change,) * 3] * 2
    if abs(change) == 2:
        assert (result.status, result.code) == ("blocked", "regression")
    else:
        assert result.status == "within_tolerance"


@pytest.mark.parametrize("frames", [1, 100])
def test_repeated_frames_cannot_supply_missing_independent_groups(frames):
    result = check_regression(*sample("a" * frames + "b", [0] * frames + [6]))

    assert result.status == "insufficient"
    for metric in result.metrics:
        assert metric.status == "insufficient"
        assert (metric.support, metric.effect, metric.low, metric.high) == (2, 3, None, None)


def test_interval_resamples_group_means_with_equal_weight():
    pytest.importorskip("scipy")
    result = check_regression(*sample("aaabc", [0, 1, 2, 4, 7]))
    metric = result.metrics[0]
    assert (metric.metric_id, metric.unit, metric.baseline_run_id) == ("error", "m", "old")
    assert (metric.support, metric.effect, metric.low, metric.high) == (3, 4, 1, 7)


@pytest.mark.parametrize("groups", [(("w0", "a"),), (("w0", "b"), ("w1", "a"))])
def test_matching_changes_to_both_actual_group_maps_are_refused(groups):
    plan, (old,), new = sample("ab", [0, 0])
    result = check_regression(
        plan,
        (old.model_copy(update={"groups": groups}),),
        new.model_copy(update={"groups": groups}),
    )
    assert (result.status, result.code, result.metrics) == ("blocked", "group_mismatch", ())


def test_missing_pairs_cannot_be_dropped_to_pass():
    plan, baseline, new = sample("abc", [0, 0, 9])
    result = check_regression(plan, baseline, new.model_copy(update={"rows": new.rows[:-2]}))
    assert (result.status, result.code) == ("blocked", "missing_measurement")


@pytest.mark.parametrize("rules", [RULES[:1], RULES + RULES[:1]])
def test_family_requires_one_rule_for_every_planned_metric(rules):
    with pytest.raises(ValidationError):
        sample("abc", [1, 2, 3], rules)


def test_supported_comparison_requires_analysis_extra(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    result = check_regression(*sample("abc", [1, 2, 3]))
    assert (result.status, result.code) == ("blocked", "analysis_unavailable")


def test_interval_overflow_cannot_pass_a_comparison():
    pytest.importorskip("scipy")
    result = check_regression(*sample("abc", [1e308] * 3))
    assert (result.status, result.code) == ("blocked", "nonfinite_interval")


@pytest.mark.parametrize("sign", [1, -1])
def test_rounding_group_means_cannot_turn_a_tie_into_a_loss(sign):
    pytest.importorskip("scipy")
    changes = [sign * delta for delta in (-10, -10, -10, 3, 4, 4, 9, 9, 10)]
    result = check_regression(*sample("aaabbbccc", changes))
    assert result.status == "within_tolerance"
    assert [metric.effect for metric in result.metrics] == [sign, sign]


def test_loss_just_above_tolerance_blocks_even_when_reported_mean_rounds_to_a_tie():
    pytest.importorskip("scipy")
    result = check_regression(*sample("abc", [nextafter(1, 2), 1, 1]))
    assert result.metrics[0].effect == 1
    assert (result.status, result.code) == ("blocked", "regression")


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize(
    ("baseline", "candidate", "expected"),
    [
        ([0.25 + 2**-54] * 3 + [0.25 - 3 * 2**-54], [1.25] * 4, "within_tolerance"),
        ([nextafter(0.5, 0)] * 4, [1.5] * 4, "blocked"),
    ],
)
def test_rounding_individual_pairs_cannot_change_verdict(baseline, candidate, expected, swap):
    pytest.importorskip("scipy")
    if swap:
        baseline, candidate = candidate, baseline
    result = check_regression(*readings("abcd", baseline, candidate))
    assert result.status == expected
    if expected == "blocked":
        assert result.code == "regression"


def test_example_reports_dependent_windows_once():
    import json
    import subprocess
    import sys

    pytest.importorskip("scipy")
    result = subprocess.run(
        [sys.executable, "examples/paired_loss.py"], check=False, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["code"] == "regression"
    assert [(m["support"], m["status"]) for m in data["metrics"]] == [
        (3, "regression"),
        (3, "within_tolerance"),
    ]
