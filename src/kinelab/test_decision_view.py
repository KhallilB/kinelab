import json
from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.decision_view import decision_view
from kinelab.summary import comparison_evidence

example = run_path("src/kinelab/test_decision_fixture.py")
sample, ROOT = example["sample"], example["ROOT"]


def test_preference_does_not_reverse_the_difference():
    result = decision_view(**sample())
    assert result.status == "review"
    assert result.first_window == "stop"
    assert [
        (r.metric_id, r.baseline, r.candidate, r.delta, r.unit, r.change) for r in result.rows
    ] == [
        ("delay", 2, 0, -2, "min", "improved"),
        ("arrival", 3, 2, -1, "min", "worsened"),
        ("departure", 1, 1, 0, "min", "unchanged"),
    ]
    assert "-2 min" in result.text()
    assert "candidate minus baseline" in result.text()


def test_missing_arrival_does_not_erase_zero_or_unchanged_readings():
    result = decision_view(**sample(missing=True))
    data = json.loads(result.model_dump_json())
    assert data["status"] == "blocked"
    delay, arrival, departure = data["rows"]
    assert delay["candidate"] == 0 and delay["unit"] == "min"
    assert arrival["candidate"] is arrival["delta"] is None
    assert departure["delta"] == 0 and departure["change"] == "unchanged"
    assert "improved" not in result.model_dump_json()
    assert (
        "0 min" in result.text() and "missing" in result.text() and "unchanged" in result.text()
    )


@pytest.mark.parametrize("change", ["missing_receipt", "swapped", "changed", "missing_summary"])
def test_unverified_outputs_cannot_claim_improvement(change):
    inputs = sample()
    if change == "missing_receipt":
        inputs["evidence"] = replace(inputs["evidence"], receipts=None)
    elif change == "swapped":
        evidence = inputs["evidence"]
        inputs["evidence"] = replace(evidence, receipts=evidence.receipts[::-1])
    elif change == "changed":
        run = inputs["candidate"]
        inputs["candidate"] = run.model_copy(
            update={"rows": (run.rows[0].model_copy(update={"value": 60.0}), *run.rows[1:])}
        )
    else:
        inputs["evidence"] = None
    result = decision_view(**inputs)
    assert result.status == "blocked"
    assert result.code in result.text() and result.next_step in result.text()
    assert "improved" not in result.model_dump_json()


def test_labels_are_project_local_and_leave_measurements_alone():
    renamed = sample(label="Waiting")
    other = sample(project="other")
    view = decision_view(**renamed)
    assert "Waiting" in view.text()
    assert json.loads(view.model_dump_json())["rows"][0]["metric_id"] == "delay"
    assert view.rows[0].unit == "min"
    assert decision_view(**other).rows[0].label == "Delay"
    other["workspace"] = renamed["workspace"]
    denied = decision_view(**other)
    assert denied.status == "blocked" and not denied.rows


def test_nearby_values_stay_distinguishable_in_text():
    view = decision_view(**sample())
    row = view.rows[0].model_copy(update={"candidate": 2.0000001, "delta": 0.0000001})
    text = view.model_copy(update={"rows": (row,)}).text()
    assert "2.0000001 min" in text and "+1e-07 min" in text


def test_receipts_from_another_comparison_cannot_back_a_matching_coverage_count():
    inputs = sample()
    inputs["evidence"] = comparison_evidence(ROOT / "comparisons.toml", "stop")
    result = decision_view(**inputs)
    assert result.status == "blocked" and not result.rows


def test_another_interval_with_the_same_count_cannot_replace_the_receipt_plan(monkeypatch):
    resolve = example["resolve_receipt"]

    def substitute(*args, **kwargs):
        plan, inventory = resolve(*args, **kwargs)
        return plan.model_copy(update={"windows": frozenset({"jump"})}), inventory

    monkeypatch.setitem(sample.__globals__, "resolve_receipt", substitute)
    result = decision_view(**sample())
    assert result.status == "blocked" and not result.rows


def test_export_and_observation_disagreement_blocks_even_with_valid_hashes(monkeypatch):
    export = example["export_bytes"]

    def substitute(rows):
        return export(rows).replace(b"delay,0,0.0,s", b"delay,0,240.0,s")

    monkeypatch.setitem(sample.__globals__, "export_bytes", substitute)
    result = decision_view(**sample())
    assert result.status == "blocked" and not result.rows


def test_both_readings_missing_still_identifies_the_planned_unit():
    from kinelab.decision_view import decision_page

    view = decision_view(**sample(missing=True))
    missing = view.rows[1].model_copy(update={"unit": "s", "baseline": None})
    only = view.model_copy(update={"rows": (missing,)})
    assert "missing (s)" in only.text()
    assert "missing (s)" in decision_page(only)
