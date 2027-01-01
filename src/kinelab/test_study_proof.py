"""Repeat a synthetic panel with the local rating host and an isolated operator process."""

import json
import re
import subprocess
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.analysis import AnalysisPlan, StudyAnalysis
from kinelab.controls import ControlGrant, ControlProtocol, ControlTrial
from kinelab.ratings import rating_app

helpers = run_path("src/kinelab/test_controls.py")
client = helpers["client"]
stimulus = run_path("examples/reach.py")["stimulus"]


def digest(data):
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def panel(root, outcome=None):
    draft = run_path("examples/blind_trials.py")["protocol"]()
    clips = [stimulus(i, "left") for i in range(1, 7)]
    scored = replace(
        draft,
        examples=tuple(
            replace(e, source_sha256=digest(pair["right"]))
            for e, pair in zip(draft.examples, clips, strict=True)
        ),
    )
    controls = replace(
        draft, study_id="references", baseline_run_id="ref-a", candidate_run_id="ref-b"
    )
    plan = AnalysisPlan(ControlProtocol(controls, scored, digest(clips), 6, 2), "realism")
    grant = ControlGrant(
        plan.protocol.fingerprint,
        plan.protocol.stimulus_sha256,
        ("ref-a", "ref-b"),
        ("baseline-run", "candidate-run"),
        outcome,
    )
    trial = ControlTrial(root, root / "panel.sqlite", plan.protocol, lambda: grant)
    return StudyAnalysis(plan, trial)


def approved(root):
    trial = panel(root).trial
    helpers["collect"](trial)
    outcome = trial.review()
    assert outcome.status == "passed" and outcome.answers == 12
    return panel(root, outcome.fingerprint)


def test_open_panel_denies_inspection_and_other_raters_tokens(tmp_path):
    trial = approved(tmp_path).trial
    assigned = trial.release()
    app = rating_app(trial.database, assigned)
    assert {route.path for route in app.routes} == {"/resume", "/ratings"}
    first, second = assigned.protocol.raters
    with client(app, first) as rater:
        for route in ("/answers", "/diagnostics", "/inspect", "/analysis"):
            for method in ("GET", "POST"):
                response = rater.request(method, route)
                assert response.status_code == 404 and response.json() == {
                    "detail": "Not Found"
                }
        other = assigned.trials_for(second)[0]["token"]
        denied = rater.post("/ratings", json={"token": other, "choice": "left"})
        assert denied.status_code == 403 and denied.json() == {"detail": "access_denied"}


def check_reply(response, trials, count, vote=None):
    assert response.status_code == 200
    item = trials[count] if count < len(trials) else None
    if item is not None:
        assert set(item) == {"token", "left", "right"}
        assert all(re.fullmatch("[0-9a-f]{32}", value) for value in item.values())
    expected = {"status": "ready"} if vote is None else {"status": "saved", **vote}
    assert response.json() == {**expected, "saved_count": count, "next": item}


def record(analysis, result):
    trial = analysis.trial
    assigned = trial.release()
    protocol = assigned.protocol
    answer = assigned.answers_for(protocol.raters[0])[0]
    pair = stimulus(protocol.examples.index(answer.example) + 1, answer.candidate_side)
    late = pair[answer.candidate_side]
    early = pair["right" if answer.candidate_side == "left" else "left"]
    assert digest(early) == answer.example.source_sha256
    assert early[1] != early[0] and late[:7] == [late[0]] * 7 and late[7] != late[0]
    grant = trial.current()
    return {
        "study": protocol.study_id,
        "inspected_source": answer.example.source_sha256,
        "control_responses": trial.review().answers,
        "controls": list(grant.control_runs),
        "scored": list(grant.scored_runs),
        "sources": result.sources,
        "raters": result.raters,
        "responses": result.responses,
        "export": result.export_sha256,
        "result": digest(asdict(result)),
    }


def test_lost_save_reopens_the_same_closed_panel(tmp_path):
    analysis = approved(tmp_path)
    trial = analysis.trial
    assigned = trial.release()
    app = rating_app(trial.database, assigned)
    votes = []
    for rater, choice in zip(assigned.protocol.raters, ("left", "right"), strict=True):
        trials = assigned.trials_for(rater)
        votes.extend([rater, item["token"], choice] for item in trials)
        first = {"token": trials[0]["token"], "choice": choice}
        with client(app, rater) as browser:
            check_reply(browser.post("/resume"), trials, 0)
            # The test observes the first reply but the restarted session never receives it.
            check_reply(browser.post("/ratings", json=first), trials, 1, first)
        app = rating_app(trial.database, trial.release())
        with client(app, rater) as browser:
            check_reply(browser.post("/resume"), trials, 1)
            for count, item in enumerate(trials, 1):
                vote = {"token": item["token"], "choice": choice}
                check_reply(browser.post("/ratings", json=vote), trials, count, vote)

    pin = analysis.preview()
    result = analysis.close(approved_export=pin)
    assert (result.sources, result.raters, result.responses, result.effect) == (6, 2, 12, 0.5)
    assert result.export_sha256 == pin
    (export,) = (tmp_path / ".closed").glob("*.json")
    sealed = export.read_bytes()
    assert sha256(sealed).hexdigest() == pin
    assert sorted(json.loads(sealed)["responses"]) == sorted(votes)
    before = record(analysis, result)
    print("Closed", json.dumps(before))
    args = [sys.executable, "-I", __file__, tmp_path, trial.current().approved_outcome, pin]
    after = json.loads(subprocess.check_output(args))
    print("Reopened", json.dumps(after))
    assert before == after


if __name__ == "__main__":
    analysis = panel(Path(sys.argv[1]), sys.argv[2])
    print(json.dumps(record(analysis, analysis.reopen(approved_export=sys.argv[3]))))
