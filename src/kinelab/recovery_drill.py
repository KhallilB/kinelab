"""Host-only recovery drill for a dedicated, open ratings panel."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import copyfile
from stat import S_ISDIR, S_ISREG
from tempfile import TemporaryDirectory

from .assignments import Assignments, _reopen
from .controls import ControlGrant, ControlTrial, _digest, _evaluate
from .ratings import _check_assignment, _has_withdrawals

_Revision = Callable[[], int | None]
_Answers = tuple[tuple[str, str, str, str], ...]
_STOP = (
    "recovery_unavailable: Keep the working study. Check permissions and withdrawals, "
    "then retry with a complete verified backup in a new directory."
)


@dataclass(frozen=True, repr=False)
class StudyBackup:
    """Keep this private pin independent of the files, under the same retention limit."""

    revision: int
    grant: ControlGrant
    answers: _Answers
    database_sha256: str
    assignment_sha256: tuple[str, ...]


def _database(path: Path):
    if not S_ISREG(path.lstat().st_mode):
        raise ValueError
    return closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True))


def _check_panel(db):
    if _has_withdrawals(db) and db.execute("SELECT 1 FROM panel_withdrawals").fetchone():
        raise ValueError


def _authority(trial: ControlTrial, revision: _Revision, restored: Path | None = None):
    generation = revision()
    if type(generation) is not int or generation < 0:
        raise ValueError
    grant = trial._grant()
    if (trial.store / ".closed").exists():
        raise ValueError
    try:
        trial.database.lstat()
    except FileNotFoundError:
        pass
    else:
        with _database(trial.database) as db:
            _check_panel(db)
    if restored is not None:
        motion = restored / "motion"
        if not S_ISREG(motion.lstat().st_mode) or _hash(motion) != grant.stimulus_sha256:
            raise ValueError
        with _database(restored / "ratings.sqlite") as db:
            study = trial._round("controls").study_id
            if not db.execute(
                "SELECT 1 FROM rating_studies WHERE study=?", (study,)
            ).fetchone():
                raise ValueError
    latest = revision()
    if type(latest) is not int or latest != generation:
        raise ValueError
    return generation, grant


def _hash(path: Path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _copy(source: Path, target: Path, digest: str | None = None):
    if not S_ISDIR(source.parent.lstat().st_mode) or not S_ISREG(source.lstat().st_mode):
        raise ValueError
    if digest is None:
        digest = _hash(source)
    copyfile(source, target)
    if _hash(target) != digest:
        raise ValueError
    return digest


def _answers(db) -> _Answers:
    return tuple(
        db.execute(
            "SELECT study, rater, trial, choice FROM ratings ORDER BY study, rater, trial"
        )
    )


def _verify(trial: ControlTrial, root: Path, pin: StudyBackup):
    database = root / "ratings.sqlite"
    if (
        _hash(database) != pin.database_sha256
        or _hash(root / "motion") != pin.grant.stimulus_sha256
    ):
        raise ValueError
    with _database(database) as db:
        if (
            db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or _answers(db) != pin.answers
        ):
            raise ValueError
        _check_panel(db)
        studies = set()
        for role, digest in zip(("controls", "scored"), pin.assignment_sha256, strict=False):
            p = trial._round(role)
            studies.add(p.study_id)
            path = root / _assignment(p.study_id)
            if _hash(path) != digest:
                raise ValueError
            assigned = Assignments(p, _reopen(path, p.protocol_sha256))
            sequences = {r: assigned.trials_for(r) for r in p.raters}
            identity = _digest([p.protocol_sha256, sequences])
            _check_assignment(db, p.study_id, identity)
            rows = [(r, t, c) for study, r, t, c in pin.answers if study == p.study_id]
            result = _evaluate(trial.protocol, assigned, identity, rows)
            if (
                role == "controls"
                and len(pin.assignment_sha256) == 2
                and (
                    result.status != "passed"
                    or result.fingerprint != pin.grant.approved_outcome
                )
            ):
                raise ValueError
        if not studies or studies != {
            s for (s,) in db.execute("SELECT study FROM rating_studies")
        }:
            raise ValueError
        if any(row[0] not in studies for row in pin.answers):
            raise ValueError


def _assignment(study: str):
    return Path(".assignments") / (sha256(study.encode()).hexdigest() + ".json")


def _install(root: Path, destination: Path, current: Callable):
    current()
    destination.mkdir(mode=0o700)
    for item in root.iterdir():
        item.rename(destination / item.name)
    current()


def backup_study(
    trial: ControlTrial, stimulus: Path, destination: Path, *, revision: _Revision
) -> StudyBackup:
    """Pin committed answers only. Supply a current, monotonic permission revision."""
    try:
        generation, grant = _authority(trial, revision)
        with TemporaryDirectory(dir=destination.parent) as staging:
            root = Path(staging)
            database = root / "ratings.sqlite"
            with _database(trial.database) as db, closing(sqlite3.connect(database)) as saved:
                db.execute("BEGIN")
                answers = _answers(db)
                tables = {
                    name
                    for (name,) in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if tables - {"rating_studies", "ratings", "panel_withdrawals"}:
                    raise ValueError
                studies = {s for (s,) in db.execute("SELECT study FROM rating_studies")}
                db.backup(saved)
                saved.execute("PRAGMA journal_mode=DELETE")
            _copy(stimulus, root / "motion", grant.stimulus_sha256)
            (root / ".assignments").mkdir(mode=0o700)
            hashes = []
            for role in ("controls", "scored"):
                study = trial._round(role).study_id
                if study in studies:
                    path = _assignment(study)
                    hashes.append(_copy(trial.store / path, root / path))
            pin = StudyBackup(generation, grant, answers, _hash(database), tuple(hashes))
            _verify(trial, root, pin)

            def current():
                if _authority(trial, revision) != (generation, grant):
                    raise ValueError

            _install(root, destination, current)
            return pin
    except Exception:  # noqa: BLE001 - Host errors can reveal private paths.
        raise ValueError(_STOP) from None


def restore_study(
    trial: ControlTrial,
    backup: Path,
    pin: StudyBackup,
    destination: Path,
    *,
    revision: _Revision,
) -> ControlTrial:
    """Verify in isolation. Reconcile later writes before issuing any new sessions."""

    def check_source():
        if _authority(trial, revision) != (pin.revision, pin.grant):
            raise ValueError

    def current():
        try:
            if _authority(trial, revision, destination) != (pin.revision, pin.grant):
                raise ValueError
            return pin.grant
        except Exception:  # noqa: BLE001 - Host errors can reveal private paths.
            raise ValueError(_STOP) from None

    try:
        check_source()
        with TemporaryDirectory(dir=destination.parent) as staging:
            root = Path(staging)
            _copy(backup / "ratings.sqlite", root / "ratings.sqlite", pin.database_sha256)
            _copy(backup / "motion", root / "motion", pin.grant.stimulus_sha256)
            (root / ".assignments").mkdir(mode=0o700)
            for role, digest in zip(
                ("controls", "scored"), pin.assignment_sha256, strict=False
            ):
                path = _assignment(trial._round(role).study_id)
                _copy(backup / path, root / path, digest)
            _verify(trial, root, pin)
            _install(root, destination, check_source)
            current()
            return replace(
                trial,
                store=destination,
                database=destination / "ratings.sqlite",
                current=current,
            )
    except Exception:  # noqa: BLE001 - Host errors can reveal private paths.
        raise ValueError(_STOP) from None
