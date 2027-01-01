import sqlite3
from contextlib import closing
from dataclasses import replace
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.ratings import rating_app
from kinelab.recovery_drill import backup_study, restore_study

helpers = run_path("src/kinelab/test_privacy.py")
study = helpers["study"]
client = helpers["client"]


def revision():
    return 1


def rows(path):
    with closing(sqlite3.connect(path)) as db:
        return tuple(db.execute("SELECT * FROM ratings ORDER BY study, rater, trial"))


def test_writer_advances_while_restored_panel_resumes_at_snapshot(study, tmp_path, monkeypatch):
    trial = helpers["tools"]["setup"](study).trial
    assigned = trial.release()
    rater = assigned.protocol.raters[0]
    first, second, third, *_ = assigned.trials_for(rater)
    browser = client(rating_app(trial.database, assigned), rater)
    with closing(sqlite3.connect(trial.database)) as db:
        db.execute("PRAGMA journal_mode=WAL")
    assert browser.post(
        "/ratings", json={"token": first["token"], "choice": "right"}
    ).is_success
    committed = rows(trial.database)
    connect = sqlite3.connect

    class ConcurrentWriter(sqlite3.Connection):
        def backup(self, target, **kwargs):
            def save(status, remaining, total):
                if remaining == total - 1 and remaining:
                    body = {"token": second["token"], "choice": "left"}
                    assert browser.post("/ratings", json=body).json()["next"] == third

            super().backup(target, pages=1, progress=save)

    backup = tmp_path / "backup"
    with monkeypatch.context() as patch:
        patch.setattr(
            sqlite3, "connect", lambda *a, **kw: connect(*a, factory=ConcurrentWriter, **kw)
        )
        pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    assert pin.answers == committed
    assert len(rows(trial.database)) == 14
    fresh = tmp_path / "fresh"
    restored = restore_study(trial, backup, pin, fresh, revision=revision)
    assert rows(restored.database) == committed
    assert (fresh / "motion").read_bytes() == b"synthetic stop"
    with client(rating_app(restored.database, restored.release()), rater) as recovered:
        assert recovered.post("/resume").json() == {
            "status": "ready",
            "saved_count": 1,
            "next": second,
        }
    assert browser.post("/resume").json()["next"] == third


@pytest.mark.parametrize(
    "damage", ["missing", "digest", "database", "existing", "revoked", "reapproved"]
)
def test_incomplete_or_stale_backup_never_replaces_live_study(study, tmp_path, damage):
    analysis = helpers["tools"]["setup"](study)
    trial = analysis.trial
    before = rows(trial.database)
    backup = tmp_path / "backup"
    pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    fresh = tmp_path / "fresh"
    if damage == "missing":
        next((backup / ".assignments").iterdir()).unlink()
    elif damage == "digest":
        (backup / "motion").write_bytes(b"different")
    elif damage == "database":
        with closing(sqlite3.connect(backup / "ratings.sqlite")) as db, db:
            db.execute("DELETE FROM ratings")
    elif damage == "existing":
        fresh = trial.store
    elif damage == "revoked":
        request = helpers["request_for"](analysis)
        request.withdraw(confirmation=request.preview().confirmation)
    current = (lambda: 3) if damage == "reapproved" else revision
    with pytest.raises(ValueError, match="recovery_unavailable"):
        restore_study(trial, backup, pin, fresh, revision=current)
    assert rows(trial.database) == before
    assert fresh == trial.store or not fresh.exists()


def test_lost_store_needs_current_authority_even_after_restore(study, tmp_path):
    analysis = helpers["tools"]["setup"](study)
    trial = analysis.trial
    backup = tmp_path / "backup"
    pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    trial.database.unlink()
    for assignment in (trial.store / ".assignments").iterdir():
        assignment.unlink()
    generation = 1
    restored = restore_study(
        trial, backup, pin, tmp_path / "fresh", revision=lambda: generation
    )
    assert restored.review().answers == 12
    generation = 3
    with pytest.raises(ValueError, match="recovery_unavailable"):
        restored.collect()


@pytest.mark.parametrize("stage", ["backup", "restore"])
def test_permission_change_during_publication_withholds_study(
    study, tmp_path, monkeypatch, stage
):
    from pathlib import Path

    analysis = helpers["tools"]["setup"](study)
    trial = analysis.trial
    backup = tmp_path / "backup"
    pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    rename = Path.rename
    generation = 1

    def revoke(*args):
        nonlocal generation
        rename(*args)
        generation = None

    monkeypatch.setattr(Path, "rename", revoke)
    with pytest.raises(ValueError, match="recovery_unavailable"):
        if stage == "backup":
            backup_study(
                trial, tmp_path / "motion", tmp_path / "other", revision=lambda: generation
            )
        else:
            restore_study(trial, backup, pin, tmp_path / "fresh", revision=lambda: generation)


@pytest.mark.parametrize("change", ["motion", "withdrawal", "missing_database"])
def test_every_restored_grant_checks_local_files(study, tmp_path, change):
    analysis = helpers["tools"]["setup"](study)
    trial = analysis.trial
    backup = tmp_path / "backup"
    pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    generation = 1
    restored = restore_study(
        trial, backup, pin, tmp_path / "fresh", revision=lambda: generation
    )
    if change == "motion":
        (restored.store / "motion").write_bytes(b"changed")
    elif change == "withdrawal":
        request = helpers["request_for"](replace(analysis, trial=restored))
        notice = request.withdraw(confirmation=request.preview().confirmation)
        assert request.preview() == notice
        for operation in (restored.review, restored.release):
            with pytest.raises(ValueError, match="panel_withdrawn"):
                operation()
        generation += 1
    else:
        restored.database.unlink()
    for operation in (restored.current, restored.collect, restored.review, restored.release):
        with pytest.raises(ValueError, match="recovery_unavailable"):
            operation()
    if change == "missing_database":
        assert not restored.database.exists()


@pytest.mark.parametrize("stage", ["backup", "restore"])
@pytest.mark.parametrize("new_revision", [3, True])
def test_final_grant_cannot_hide_reapproval(study, tmp_path, stage, new_revision):
    trial = helpers["tools"]["setup"](study).trial
    backup = tmp_path / "backup"
    pin = backup_study(trial, tmp_path / "motion", backup, revision=revision)
    destination = tmp_path / "fresh"
    generation = 1

    def renew():
        nonlocal generation
        if destination.exists():
            generation = new_revision
        return trial.current()

    renewed = replace(trial, current=renew)
    with pytest.raises(ValueError, match="recovery_unavailable"):
        if stage == "backup":
            backup_study(renewed, tmp_path / "motion", destination, revision=lambda: generation)
        else:
            restore_study(renewed, backup, pin, destination, revision=lambda: generation)
