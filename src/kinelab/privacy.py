"""Host-only withdrawal of consent for one pseudonymous fixed-panel participant."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from hashlib import sha256

from .analysis import StudyAnalysis
from .assignments import Assignments, _reopen
from .controls import _digest
from .ratings import _check_assignment, _has_withdrawals


@dataclass(frozen=True)
class Notice:
    status: str
    controls: int
    scored: int
    export_status: str
    supersedes: str | None
    effects: str
    confirmation: str | None = None


@dataclass(frozen=True, repr=False)
class Withdrawal:
    """Bind both grants to a single monotonic host revision.
    Advance on every change including regrant. Return None during updates.
    """

    analysis: StudyAnalysis
    rater: str
    days: int
    backup_days: int
    current: Callable[[], str | None]
    revision: Callable[[], int | None]

    @property
    def effects(self):
        purpose = (
            "movement preference"
            if self.analysis.plan.endpoint == "realism"
            else "identification"
        )
        return (
            f"Your consent covers blind {purpose} research. You can rate only your own trials. "
            "Withdrawal ends your access in both rounds and stops use of this panel. "
            "Any frozen export and conclusions require review. Nothing is erased or rewritten. "
            f"The host limits private responses and exports to {self.days} days from collection "
            f"and backups to {self.backup_days} days from collection. "
            "The owner must enforce expiry, restrict external copies, and reapply withdrawals "
            "before restoring backups. A restricted withdrawal record remains for audit."
        )

    @property
    def scope(self):
        plan = self.analysis.plan
        return _digest(["withdrawal-v1", plan.protocol.fingerprint, self.rater, self.effects])

    def preview(self) -> Notice:
        return self._run(None)

    def withdraw(self, *, confirmation: str) -> Notice:
        if type(confirmation) is not str or not confirmation:
            raise ValueError("confirmation_required")
        return self._run(confirmation)

    def _revision(self):
        value = self.revision()
        if type(value) is not int or value < 0:
            raise ValueError
        return value

    def _authorize(self):
        trial = self.analysis.trial
        grant = trial._grant()
        if (
            trial.protocol != self.analysis.plan.protocol
            or self.rater not in trial.protocol.scored.raters
            or any(type(n) is not int or n < 1 for n in (self.days, self.backup_days))
            or self.current() != self.scope
        ):
            raise ValueError
        return grant

    def _run(self, confirmation):
        trial = self.analysis.trial
        try:
            revision = self._revision()
            grant = self._authorize()
            controls, scored = (trial._round(role) for role in ("controls", "scored"))
            key = (controls.study_id, scored.study_id, controls.raters.index(self.rater))
            uri = trial.database.resolve().as_uri() + (
                "?mode=rw" if confirmation else "?mode=ro"
            )
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                db.execute("BEGIN IMMEDIATE" if confirmation else "BEGIN")
                row = None
                if _has_withdrawals(db):
                    row = db.execute(
                        "SELECT scope, notice FROM panel_withdrawals "
                        "WHERE controls=? AND scored=? AND slot=?",
                        key,
                    ).fetchone()
                if row:
                    if row[0] != self.scope:
                        raise ValueError
                    notice = Notice(**json.loads(row[1]))
                else:
                    notice = self._snapshot(db, controls, scored, grant, revision)
                if grant != self._authorize() or revision != self._revision():
                    raise ValueError
                if row or confirmation is None:
                    return notice
                if confirmation == notice.confirmation:
                    result = replace(notice, status="withdrawn", confirmation=None)
                    db.execute("""CREATE TABLE IF NOT EXISTS panel_withdrawals (
                        controls TEXT NOT NULL, scored TEXT NOT NULL, slot INTEGER NOT NULL,
                        scope TEXT NOT NULL, notice TEXT NOT NULL,
                        PRIMARY KEY (controls, scored, slot)
                    )""")
                    db.execute(
                        "INSERT INTO panel_withdrawals VALUES (?, ?, ?, ?, ?)",
                        (*key, self.scope, json.dumps(asdict(result))),
                    )
                    return result
        except Exception:  # noqa: BLE001 - Host failures may contain private identifiers.
            raise ValueError("withdrawal_unavailable") from None
        raise ValueError("confirmation_required")

    def _snapshot(self, db, controls, scored, grant, revision):
        trial = self.analysis.trial
        counts = []
        evidence = []
        for protocol in (controls, scored):
            study = protocol.study_id
            registered = db.execute(
                "SELECT identity FROM rating_studies WHERE study=?", (study,)
            ).fetchone()
            if registered or protocol is controls:
                name = sha256(study.encode()).hexdigest() + ".json"
                saved = _reopen(trial.store / ".assignments" / name, protocol.protocol_sha256)
                assigned = Assignments(protocol, saved)
                sequences = {r: assigned.trials_for(r) for r in protocol.raters}
                _check_assignment(db, study, _digest([protocol.protocol_sha256, sequences]))
            rows = db.execute(
                "SELECT rater, trial, choice FROM ratings WHERE study=? ORDER BY rater, trial",
                (study,),
            ).fetchall()
            counts.append(sum(r == self.rater for r, _, _ in rows))
            evidence.append([registered, rows])
        path = self.analysis._path
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError
        pin = None
        if path.exists():
            payload = path.read_bytes()
            export = json.loads(payload)
            if (
                export["protocol"] != trial.protocol.fingerprint
                or export["control"] != grant.approved_outcome
            ):
                raise ValueError
            if self.analysis.plan.endpoint == "realism":
                registration, votes = evidence[1]
                if registration != (export["assignment"],) or votes != [
                    tuple(row) for row in export["responses"]
                ]:
                    raise ValueError
            pin = sha256(payload).hexdigest()
            if self.analysis.plan.endpoint == "identification":
                counts[1] += sum(r == self.rater for r, _, _ in export["responses"])
        confirmation = _digest([self.scope, revision, asdict(grant), evidence, pin])
        return Notice(
            "confirmation_required",
            *counts,
            "review_required" if pin else "none",
            pin,
            self.effects,
            confirmation,
        )
