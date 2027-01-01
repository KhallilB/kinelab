import sqlite3
from dataclasses import asdict, replace
from hashlib import sha256
from math import log, sqrt
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.analysis import AnalysisPlan, Identification, StudyAnalysis
from kinelab.balance import Quota, Stratum
from kinelab.ratings import rating_app

helpers = run_path("src/kinelab/test_controls.py")
study = helpers["study"]
client = helpers["client"]
LABELS = ("one", "two", "three")


def setup(study, *, identification=False, repeat=False, control="balanced"):
    trial, state = study
    raw = trial.protocol
    strata = tuple(Stratum("lead", "turn", label) for label in LABELS)

    def round_plan(p):
        examples = tuple(replace(e, stratum=strata[i // 2]) for i, e in enumerate(p.examples))
        if repeat:
            examples += (examples[0],)
        plan = replace(
            p.plan, quotas=tuple(Quota(s, 1, 1) for s in strata), max_uses_per_source=2
        )
        return replace(p, plan=plan, examples=examples)

    raw = replace(raw, controls=round_plan(raw.controls), scored=round_plan(raw.scored))
    plan = (
        AnalysisPlan(raw, "identification", LABELS)
        if identification
        else AnalysisPlan(raw, "realism")
    )
    trial = replace(trial, protocol=plan.protocol)
    state[0] = replace(state[0], approved_protocol=plan.protocol.fingerprint)
    helpers["collect"](trial, control)
    state[0] = replace(state[0], approved_outcome=trial.review().fingerprint)
    return StudyAnalysis(plan, trial)


def score(analysis, missing=False):
    trial = analysis.trial
    assigned = trial.release()
    app = rating_app(trial.database, assigned)
    for i, rater in enumerate(assigned.protocol.raters):
        with client(app, rater) as browser:
            for j, answer in enumerate(assigned.answers_for(rater)):
                if missing and i == 1 and j == 5:
                    break
                choice = answer.candidate_side
                if i and j < 3:
                    choice = "left" if choice == "right" else "right"
                assert (
                    browser.post(
                        "/ratings", json={"token": answer.token, "choice": choice}
                    ).status_code
                    == 200
                )
    return assigned.protocol.study_id


@pytest.mark.parametrize("repeat", [False, True])
def test_realism_fixed_panel_closes_once(study, repeat):
    analysis = setup(study, repeat=repeat)
    study_id = score(analysis)
    pin = analysis.preview()
    with pytest.raises(ValueError):
        analysis.close(approved_export="0" * 64)
    result = analysis.close(approved_export=pin)
    assert (result.sources, result.raters, result.responses) == (6, 2, 12)
    assert result.effect == 0.75
    assert result.interval_95 == pytest.approx((0.75 - sqrt(log(40) / 12), 1))
    assert result.confusion == ()
    assert result.export_sha256 == pin
    assert "rater-a" not in str(asdict(result))
    assert analysis.reopen(approved_export=pin) == result
    with pytest.raises(ValueError, match="already_closed"):
        analysis.close(approved_export=pin)
    with sqlite3.connect(analysis.trial.database) as db:
        db.execute("UPDATE ratings SET choice='left' WHERE study=?", (study_id,))
    with pytest.raises(ValueError):
        analysis.reopen(approved_export=pin)


def test_incomplete_responses_and_control_failure_block_independently(study):
    analysis = setup(study)
    score(analysis, missing=True)
    with pytest.raises(ValueError, match="incomplete"):
        analysis.preview()
    score(analysis)
    pin = analysis.preview()
    with sqlite3.connect(analysis.trial.database) as db:
        db.execute("UPDATE ratings SET choice='left' WHERE study LIKE 'controls-%'")
    assert analysis.trial.review().status == "failed"
    with pytest.raises(ValueError, match="control_not_approved"):
        analysis.close(approved_export=pin)


def test_identification_is_a_distinct_preregistered_export(study):
    analysis = setup(study, identification=True)
    assigned = analysis.trial.release()
    rows = tuple(
        Identification(
            r,
            a.token,
            a.example.stratum.identity
            if i == 0
            else {"one": "two", "two": "two", "three": None}[a.example.stratum.identity],
        )
        for i, r in enumerate(assigned.protocol.raters)
        for a in assigned.answers_for(r)
    )
    for invalid in (
        None,
        rows[:-1],
        rows + rows[:1],
        rows[1:] + (replace(rows[0], label="unknown"),),
        rows[1:] + (replace(rows[0], token="unassigned"),),
    ):
        with pytest.raises(ValueError):
            analysis.preview(identifications=invalid)
    pin = analysis.preview(identifications=rows)
    assert pin == analysis.preview(identifications=rows[::-1])
    result = analysis.close(approved_export=pin, identifications=rows)
    assert result.confusion == ((2, 2, 0), (0, 4, 0), (0, 0, 2))
    assert result.abstentions == (0, 0, 2)
    assert result.effect == pytest.approx(8 / 12)
    assert result.responses == 12
    with pytest.raises(ValueError):
        replace(analysis, plan=replace(analysis.plan, labels=LABELS[::-1])).reopen(
            approved_export=pin, identifications=rows
        )
    study[1][0] = None
    with pytest.raises(ValueError):
        analysis.reopen(approved_export=pin, identifications=rows)


def test_closure_pins_private_response_bytes_without_answer_key(study):
    analysis = setup(study)
    score(analysis)
    pin = analysis.preview()
    with pytest.raises(ValueError, match="closure_unavailable"):
        analysis.reopen(approved_export=pin)
    result = analysis.close(approved_export=pin)
    (path,) = (analysis.trial.store / ".closed").iterdir()
    payload = path.read_bytes()
    assert sha256(payload).hexdigest() == result.export_sha256
    assert b"candidate_side" not in payload
    path.write_bytes(payload + b" ")
    with pytest.raises(ValueError, match="closure_mismatch"):
        analysis.reopen(approved_export=pin)


def test_hold_endpoint_and_roster_fixed_before_collection(study):
    design = setup(study).plan.design
    with pytest.raises(ValueError):
        AnalysisPlan(design, "realism", LABELS)
    for invalid in (LABELS[:-1], LABELS + LABELS[:1]):
        with pytest.raises(ValueError):
            AnalysisPlan(design, "identification", invalid)
    plan = AnalysisPlan(design, "identification", LABELS)
    assert plan.protocol.fingerprint != AnalysisPlan(design, "realism").protocol.fingerprint


@pytest.mark.parametrize("operation", ["close", "reopen"])
@pytest.mark.parametrize("change", ["control", "revoke"])
def test_recheck_approval_after_scored_read(study, monkeypatch, operation, change):
    from kinelab import analysis

    panel = setup(study)
    score(panel)
    pin = panel.preview()
    if operation == "reopen":
        panel.close(approved_export=pin)
    read = analysis._ratings

    def interrupted(*args):
        rows = read(*args)
        if change == "control":
            with sqlite3.connect(panel.trial.database) as db:
                db.execute("UPDATE ratings SET choice='left' WHERE study LIKE 'controls-%'")
        else:
            study[1][0] = None
        return rows

    monkeypatch.setattr(analysis, "_ratings", interrupted)
    with pytest.raises(ValueError, match="control_not_approved|control_unavailable"):
        getattr(panel, operation)(approved_export=pin)
    if operation == "close":
        assert not panel._path.exists()


@pytest.mark.parametrize("change", ["approval", "control", "score", "export"])
def test_publication_drift_withholds_result(study, monkeypatch, change):
    from kinelab import analysis

    panel = setup(study)
    score(panel)
    pin = panel.preview()
    publish = analysis._publish

    def interrupted(*args, **kwargs):
        path = publish(*args, **kwargs)
        if change == "approval":
            study[1][0] = replace(study[1][0], approved_outcome=None)
        elif change == "export":
            path.write_bytes(b"changed")
        else:
            pattern = "controls-%" if change == "control" else "scored-%"
            with sqlite3.connect(panel.trial.database) as db:
                db.execute("UPDATE ratings SET choice='left' WHERE study LIKE ?", (pattern,))
        return path

    monkeypatch.setattr(analysis, "_publish", interrupted)
    with pytest.raises(ValueError):
        panel.close(approved_export=pin)
    assert panel._path.exists()


def test_revoke_during_closure_read_withholds_result(study, monkeypatch):
    from pathlib import Path

    panel = setup(study)
    score(panel)
    pin = panel.preview()
    panel.close(approved_export=pin)
    read = Path.read_bytes

    def interrupted(path):
        data = read(path)
        if path == panel._path:
            study[1][0] = None
        return data

    monkeypatch.setattr(Path, "read_bytes", interrupted)
    with pytest.raises(ValueError, match="control_unavailable"):
        panel.reopen(approved_export=pin)
