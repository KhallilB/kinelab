import sqlite3
from dataclasses import replace
from hashlib import sha256
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.controls import ControlGrant, ControlProtocol, ControlTrial
from kinelab.ratings import rating_app

client = run_path("src/kinelab/test_ratings.py")["client"]


@pytest.fixture
def study(tmp_path):
    scored = run_path("examples/blind_trials.py")["protocol"]()
    controls = replace(
        scored,
        study_id="references",
        baseline_run_id="ref-a",
        candidate_run_id="ref-b",
        examples=tuple(
            replace(e, source_sha256=f"{i:064x}") for i, e in enumerate(scored.examples, 20)
        ),
    )
    stimulus = tmp_path / "motion"
    stimulus.write_bytes(b"synthetic stop")

    def revision():
        return sha256(stimulus.read_bytes()).hexdigest()

    plan = ControlProtocol(controls, scored, revision(), 6, 2)
    grant = ControlGrant(
        plan.fingerprint, revision(), ("ref-a", "ref-b"), ("baseline-run", "candidate-run")
    )
    state = [grant]

    def current():
        return replace(state[0], stimulus_sha256=revision()) if state[0] else None

    return ControlTrial(tmp_path, tmp_path / "ratings.sqlite", plan, current), state


def collect(trial, mode="balanced"):
    assignments = trial.collect()
    app = rating_app(trial.database, assignments)
    for rater in assignments.protocol.raters:
        with client(app, rater) as browser:
            answers = assignments.answers_for(rater)
            sides = {"left": 0, "right": 0}
            for i, answer in enumerate(answers):
                if mode == "partial" and i == 5:
                    break
                next_trial = browser.post("/resume").json()["next"]
                assert set(next_trial) == {"token", "left", "right"}
                side = answer.candidate_side
                sides[side] += 1
                choice = "left"
                if mode == "candidate":
                    choice = side
                if mode == "balanced" and sides[side] == 1:
                    choice = "right"
                assert (
                    browser.post(
                        "/ratings", json={"token": next_trial["token"], "choice": choice}
                    ).status_code
                    == 200
                )
    return assignments


@pytest.mark.parametrize(
    "mode,status",
    [
        ("partial", "insufficient"),
        ("left", "failed"),
        ("candidate", "failed"),
        ("balanced", "passed"),
    ],
)
def test_only_approved_complete_control_opens_scoring(study, mode, status):
    trial, state = study
    controls = collect(trial, mode)
    result = trial.review()
    assert result.status == status
    assert result.answers == (10 if mode == "partial" else 12)
    assert result.independent < 6 if mode == "partial" else result.independent == 6
    assert result.protocol_sha256 == trial.protocol.fingerprint
    assert result == replace(trial).review()
    with pytest.raises(ValueError):
        trial.release()
    state[0] = replace(state[0], approved_outcome=result.fingerprint)
    if mode != "balanced":
        with pytest.raises(ValueError):
            trial.release()
        assert len(list((trial.store / ".assignments").iterdir())) == 1
        return
    scored = trial.release()
    assert scored.protocol.examples == trial.protocol.scored.examples
    assert scored.protocol.study_id != controls.protocol.study_id
    assert scored.protocol.seed != controls.protocol.seed
    app = rating_app(trial.database, scored)
    assert client(app, scored.protocol.raters[0]).post("/resume").json()["saved_count"] == 0
    assert scored == trial.release()


@pytest.mark.parametrize("change", ["stimulus", "revoke", "rules", "answer", "receipt"])
def test_old_outcome_cannot_release_scoring(study, change):
    trial, state = study
    collect(trial)
    state[0] = replace(state[0], approved_outcome=trial.review().fingerprint)
    if change == "stimulus":
        (trial.store / "motion").write_bytes(b"revised stop")
    elif change == "revoke":
        state[0] = None
    elif change == "rules":
        trial = replace(trial, protocol=replace(trial.protocol, max_imbalance=4))
        state[0] = replace(state[0], approved_protocol=trial.protocol.fingerprint)
    elif change == "receipt":
        state[0] = replace(state[0], scored_runs=("other", "candidate-run"))
    else:
        with sqlite3.connect(trial.database) as db:
            db.execute(
                "UPDATE ratings SET choice=CASE choice WHEN 'left' THEN 'right' ELSE 'left' END"
            )
    with pytest.raises(ValueError):
        trial.release()
    assert len(list((trial.store / ".assignments").iterdir())) == 1


def test_control_examples_cannot_be_scored(study):
    trial, _ = study
    with pytest.raises(ValueError):
        replace(
            trial.protocol,
            controls=replace(trial.protocol.controls, examples=trial.protocol.scored.examples),
        )


def test_fully_answered_sample_still_needs_enough_independent_sources(study):
    trial, state = study
    plan = replace(trial.protocol, minimum_sources=7)
    state[0] = replace(state[0], approved_protocol=plan.fingerprint)
    trial = replace(trial, protocol=plan)
    collect(trial)
    result = trial.review()
    assert (result.answers, result.independent, result.status) == (12, 6, "insufficient")


def test_withdrawal_before_return_cannot_release_scored_trials(study):
    trial, state = study
    collect(trial)
    state[0] = replace(state[0], approved_outcome=trial.review().fingerprint)

    def live():
        if len(list((trial.store / ".assignments").iterdir())) == 2:
            return None
        return trial.current()

    with pytest.raises(ValueError, match="control_unavailable"):
        replace(trial, current=live).release()


@pytest.mark.parametrize("stage", ["before_assignment", "before_return"])
def test_grant_cannot_release_changed_responses(study, stage):
    trial, state = study
    collect(trial)
    state[0] = replace(state[0], approved_outcome=trial.review().fingerprint)
    calls = 0

    def live():
        nonlocal calls
        calls += 1
        assigned = len(list((trial.store / ".assignments").iterdir())) == 2
        if (stage == "before_assignment" and calls == 3) or (
            stage == "before_return" and assigned
        ):
            with sqlite3.connect(trial.database) as db:
                db.execute("UPDATE ratings SET choice='left'")
        return trial.current()

    with pytest.raises(ValueError, match="control_not_approved"):
        replace(trial, current=live).release()
    assert trial.review().status == "failed"
    if stage == "before_assignment":
        assert len(list((trial.store / ".assignments").iterdir())) == 1
