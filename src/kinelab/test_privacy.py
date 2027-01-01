import sqlite3
from contextlib import closing
from dataclasses import asdict, replace
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.forensics import compare_cue
from kinelab.privacy import Withdrawal
from kinelab.ratings import rating_app

tools = run_path("src/kinelab/test_analysis.py")
study = tools["study"]
client = tools["client"]


def request_for(analysis, index=0):
    rater = analysis.trial.protocol.scored.raters[index]
    request = Withdrawal(analysis, rater, 30, 90, lambda: request.scope, lambda: 0)
    return request


@pytest.mark.parametrize("closed", [False, True])
def test_preview_then_revoke_both_rounds_without_rewriting_results(study, closed, caplog):
    analysis = tools["setup"](study)
    trial = analysis.trial
    controls = trial.collect()
    tools["score"](analysis)
    scored = trial.release()
    app = rating_app(trial.database, scored)
    first, other = scored.protocol.raters
    active = client(app, first)
    pin = analysis.preview()
    if closed:
        analysis.close(approved_export=pin)
        original = analysis._path.read_bytes()
    request = request_for(analysis)
    preview = request.preview()
    assert preview.status == "confirmation_required"
    assert (preview.controls, preview.scored) == (6, 6)
    assert preview.export_status == ("review_required" if closed else "none")
    for term in ("consent", "30 days", "90 days", "backups", "access", "review"):
        assert term in preview.effects.lower()
    for bad in ("", "0" * 64, request_for(analysis, 1).preview().confirmation):
        with pytest.raises(ValueError, match="confirmation_required"):
            request.withdraw(confirmation=bad)
    assert active.post("/resume").status_code == 200
    notice = request.withdraw(confirmation=preview.confirmation)
    assert notice.status == "withdrawn"
    assert notice.supersedes == (pin if closed else None)
    assert notice.confirmation is None
    assert request_for(replace(analysis)).preview() == notice
    assert active.post("/resume").status_code == 403
    for assigned in (controls, scored):
        restarted = rating_app(trial.database, assigned)
        with client(restarted, first) as revoked:
            assert revoked.post("/resume").status_code == 403
            token = assigned.trials_for(first)[0]["token"]
            body = {"token": token, "choice": "left"}
            assert revoked.post("/ratings", json=body).status_code == 403
        assert client(restarted, other).post("/resume").status_code == 200
    for use in (
        trial.release,
        trial.review,
        analysis.preview,
        lambda: analysis.close(approved_export=pin),
        lambda: analysis.reopen(approved_export=pin),
    ):
        with pytest.raises(ValueError, match="panel_withdrawn"):
            use()
    if closed:
        assert original == analysis._path.read_bytes()
    else:
        assert not analysis._path.exists()
    assert first not in str((asdict(preview), asdict(notice), request, caplog.text))


def test_approval_and_confirmation_bound_to_live_scope(study):
    analysis = tools["setup"](study)
    request = request_for(analysis)
    preview = request.preview()
    assert preview.scored == 0
    tools["score"](analysis)
    with pytest.raises(ValueError, match="confirmation_required"):
        request.withdraw(confirmation=preview.confirmation)
    for denied in (
        replace(request, current=lambda: None),
        replace(request, days=60),
        replace(request, rater="restricted-marker"),
    ):
        with pytest.raises(ValueError, match="withdrawal_unavailable"):
            denied.preview()
    study[1][0] = None
    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        request.preview()


def test_withdrawal_also_invalidates_closed_identification_diagnostics(study):
    analysis, rows, plan, catalog = run_path("src/kinelab/test_forensics.py")["panel"](study)
    request = request_for(analysis)
    preview = request.preview()
    assert preview.scored == len(rows) // 2 == 6
    request.withdraw(confirmation=preview.confirmation)
    with pytest.raises(ValueError, match="panel_withdrawn"):
        replace(analysis).reopen(approved_export=plan.export, identifications=rows)
    with pytest.raises(ValueError, match="cue_unavailable"):
        compare_cue(
            replace(analysis),
            rows,
            plan,
            revision=lambda: 0,
            grant=lambda: plan.fingerprint,
            load=catalog.__getitem__,
        )


def test_confirmation_cannot_cross_closure_or_revoke_another_participant(study):
    analysis = tools["setup"](study)
    tools["score"](analysis)
    request = request_for(analysis)
    initial = request.preview()
    pin = analysis.preview()
    analysis.close(approved_export=pin)
    with pytest.raises(ValueError, match="confirmation_required"):
        request.withdraw(confirmation=initial.confirmation)
    assert analysis.reopen(approved_export=pin).responses == 12
    for index in range(2):
        scoped = request_for(analysis, index)
        preview = scoped.preview()
        notice = scoped.withdraw(confirmation=preview.confirmation)
        assert notice.supersedes == pin
    with (
        closing(sqlite3.connect(analysis.trial.database)) as db,
        closing(sqlite3.connect(":memory:")) as backup,
    ):
        db.backup(backup)
        notices = backup.execute("SELECT notice FROM panel_withdrawals").fetchall()
        assert len(notices) == 2
        assert all(r not in str(notices) for r in analysis.trial.protocol.scored.raters)
        assert backup.execute("SELECT count(*) FROM ratings").fetchone() == (24,)


def test_late_approval_loss_does_not_commit_or_disclose(study, caplog):
    analysis = tools["setup"](study)
    request = request_for(analysis)
    preview = request.preview()
    approvals = iter([request.scope, None])
    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        replace(request, current=lambda: next(approvals)).withdraw(
            confirmation=preview.confirmation
        )
    assert request.preview() == preview

    def rejected():
        raise ValueError("restricted-marker")

    with pytest.raises(ValueError, match="^withdrawal_unavailable$"):
        replace(request, current=rejected).preview()
    assert "restricted-marker" not in caplog.text


def test_withdrawal_during_final_grant_check_withholds_control_result(study):
    analysis = tools["setup"](study)
    request = request_for(analysis)
    preview = request.preview()
    checks = 0

    def current():
        nonlocal checks
        checks += 1
        if checks == 2:
            request.withdraw(confirmation=preview.confirmation)
        return analysis.trial.current()

    with pytest.raises(ValueError, match="panel_withdrawn"):
        replace(analysis.trial, current=current).review()


@pytest.mark.parametrize("operation", ["preview", "withdraw", "notice"])
def test_final_study_grant_cannot_revoke_participant_scope(study, operation):
    analysis = tools["setup"](study)
    request = request_for(analysis)
    confirmation = request.preview().confirmation
    if operation == "notice":
        request.withdraw(confirmation=confirmation)
    scope = request.scope
    epoch = reads = 0

    def grant():
        nonlocal reads, scope, epoch
        reads += 1
        if reads == 2:
            scope = None
            epoch += 1
        return analysis.trial.current()

    trial = replace(analysis.trial, current=grant)
    affected = replace(
        request,
        analysis=replace(analysis, trial=trial),
        current=lambda: scope,
        revision=lambda: epoch,
    )
    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        if operation == "withdraw":
            affected.withdraw(confirmation=confirmation)
        else:
            affected.preview()
    assert reads == 2
    if operation == "withdraw":
        assert request.preview().status == "confirmation_required"


@pytest.mark.parametrize("bad", [None, True, False, -1, 0.0])
def test_unavailable_or_invalid_authority_revision_is_refused(study, bad):
    request = request_for(tools["setup"](study))
    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        replace(request, revision=lambda: bad).preview()


def test_regrant_invalidates_confirmation_and_final_scope_cannot_change_grants(study):
    request = request_for(tools["setup"](study))
    preview = request.preview()
    epoch = 2
    changed = replace(request, revision=lambda: epoch)
    with pytest.raises(ValueError, match="confirmation_required"):
        changed.withdraw(confirmation=preview.confirmation)
    reads = 0

    def current():
        nonlocal epoch, reads
        reads += 1
        if reads == 2:
            epoch += 2
        return request.scope

    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        replace(changed, current=current).preview()


def test_controls_backup_cannot_understate_sealed_scored_responses(study):
    analysis = tools["setup"](study)
    path = analysis.trial.database
    with closing(sqlite3.connect(":memory:")) as backup:
        with closing(sqlite3.connect(path)) as db:
            db.backup(backup)
        tools["score"](analysis)
        analysis.close(approved_export=analysis.preview())
        with closing(sqlite3.connect(path)) as db:
            backup.backup(db)
    with pytest.raises(ValueError, match="withdrawal_unavailable"):
        request_for(analysis).preview()
