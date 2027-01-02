import json
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

from kinelab.hypothesis import review_decision, verify_decision
from kinelab.snapshot import SnapshotError

EXAMPLE = Path(__file__).parents[1] / "examples" / "verified-run"


def draft():
    raw = (EXAMPLE / "receipt.json").read_bytes()
    receipt = json.loads(raw)
    return {
        "schema": "decision-plan-v1",
        "project": "movement",
        "plan_sha256": receipt["plan"]["sha256"],
        "receipt_sha256": sha256(raw).hexdigest(),
        "policy_sha256": receipt["policy"]["sha256"],
        "approval_revision": "review-1",
        "candidate_run_id": "stop-01",
        "hypothesis": "The candidate reduces heel drift by at least 0.1 mm.",
        "falsifier": "Heel drift decreases by less than 0.1 mm.",
        "allowed_exclusions": [],
        "coverage": {
            "schema": "coverage-v1",
            "split": "demo",
            "dataset_sha256": receipt["dataset"]["sha256"],
            "evaluator_sha256": receipt["evaluator"]["sha256"],
            "windows": ["stop"],
        },
        "metrics": [
            {
                "metric_id": "drift_mm",
                "unit": "mm",
                "definition_sha256": receipt["evaluator"]["sha256"],
                "baseline_run_id": "original",
                "direction": "decrease",
                "margin": "0.1",
            }
        ],
        "result": None,
    }


def approval():
    return {
        "approved_sha256": review_decision(json.dumps(draft())).decision_sha256,
        "receipt_source": (EXAMPLE / "receipt.json").read_bytes(),
        "root": EXAMPLE,
        "approved_project": "movement",
        "current_policy_sha256": draft()["policy_sha256"],
    }


def test_reopen_approved_question_before_recording_any_result():
    source = json.dumps(draft())
    reviewed = review_decision(source)
    saved = reviewed.model_dump_json()
    assert json.loads(saved) == draft()
    frozen = verify_decision(saved, **approval())
    assert frozen.falsifier == "Heel drift decreases by less than 0.1 mm."
    assert frozen.metrics[0].metric_id == "drift_mm"
    assert frozen.metrics[0].unit == "mm"
    assert frozen.coverage.windows == {"stop"}
    assert frozen.metrics[0].baseline_run_id == "original"
    assert frozen.result is None


@pytest.mark.parametrize(
    "edit",
    [
        {"margin": "0.100000000000000000001"},
        {"unit": "N"},
        {"direction": "increase"},
        {"baseline_run_id": "replacement"},
        {"definition_sha256": "d" * 64},
    ],
)
def test_post_result_edit_requires_fresh_review(edit):
    trusted = approval()
    changed = draft()
    changed["metrics"][0].update(edit)
    with pytest.raises(ValueError, match="approval_mismatch"):
        verify_decision(json.dumps(changed), **trusted)


@pytest.mark.parametrize(
    "edit",
    [
        {"approval_revision": "review-2"},
        {"allowed_exclusions": ["missed-event"]},
        {"falsifier": "Any improvement counts."},
        {"policy_sha256": "a" * 64},
    ],
)
def test_whole_question_is_bound_to_approval(edit):
    with pytest.raises(ValueError, match="approval_mismatch"):
        verify_decision(json.dumps(draft() | edit), **approval())


def test_current_policy_must_still_authorize_reviewed_inputs(tmp_path):
    source = json.dumps(draft())
    trusted = approval()
    with pytest.raises(ValueError, match="policy_mismatch"):
        verify_decision(source, **(trusted | {"current_policy_sha256": "b" * 64}))
    root = copytree(EXAMPLE, tmp_path / "demo")
    (root / "projects.toml").write_text("changed")
    with pytest.raises(SnapshotError, match="stale_input"):
        verify_decision(source, **(trusted | {"root": root}))


@pytest.mark.parametrize(
    "field", ["candidate_run_id", "plan_sha256", "coverage", "policy_sha256"]
)
def test_approved_draft_must_match_receipt(field):
    changed = draft()
    changed[field] = {
        "candidate_run_id": "another",
        "plan_sha256": "b" * 64,
        "coverage": changed["coverage"] | {"windows": ["other"]},
        "policy_sha256": "b" * 64,
    }[field]
    source = json.dumps(changed)
    trusted = approval()
    trusted["approved_sha256"] = review_decision(source).decision_sha256
    trusted["current_policy_sha256"] = changed["policy_sha256"]
    with pytest.raises(ValueError, match="receipt_mismatch"):
        verify_decision(source, **trusted)


@pytest.mark.parametrize(
    "edit",
    [{"result": "passed"}, {"falsifier": " "}, {"approved": True}, {"metrics": []}],
)
def test_draft_rejects_partial_or_self_approved_questions(edit):
    with pytest.raises(ValueError):
        review_decision(json.dumps(draft() | edit))


@pytest.mark.parametrize("margin", ["NaN", "Inf", 0.1, True, None])
def test_margins_require_exact_decimal_text(margin):
    data = draft()
    data["metrics"][0]["margin"] = margin
    with pytest.raises(ValueError):
        review_decision(json.dumps(data))


def test_duplicate_fields_cannot_hide_a_margin_change():
    source = json.dumps(draft()).replace('"margin":', '"margin":"5","margin":')
    with pytest.raises(ValueError, match="duplicate_field"):
        review_decision(source)


def test_same_run_id_with_different_seed_requires_new_approval():
    trusted = approval()
    receipt = json.loads(trusted["receipt_source"])
    trusted["receipt_source"] = json.dumps(receipt | {"seed": 2}).encode()
    with pytest.raises(ValueError, match="receipt_mismatch"):
        verify_decision(json.dumps(draft()), **trusted)


@pytest.mark.parametrize("field", ["hypothesis", "falsifier"])
@pytest.mark.parametrize("text", ["\u200b", "\ufe0f", "\u034f", "\u2800", "\u3164", " \u115f."])
def test_review_requires_visible_content(field, text):
    with pytest.raises(ValueError):
        review_decision(json.dumps(draft() | {field: text}))


def test_review_accepts_non_latin_statements():
    text = "かかとのずれが減る。"
    assert review_decision(json.dumps(draft() | {"hypothesis": text})).hypothesis == text
