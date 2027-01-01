"""Host-only calibration on independent reference recordings before scored release."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import PositiveInt
from pydantic.dataclasses import dataclass as validated

from .assignments import (
    _STRICT,
    AssignmentProtocol,
    Assignments,
    _layout,
    _reopen,
    assign_trials,
)
from .pairing import Digest
from .ratings import _check_assignment, _withdrawn


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@validated(frozen=True, config=_STRICT)
class ControlProtocol:
    controls: AssignmentProtocol
    scored: AssignmentProtocol
    stimulus_sha256: Digest
    minimum_sources: PositiveInt
    max_imbalance: int

    def __post_init__(self):
        a, b = self.controls, self.scored
        refs = {e.source_sha256 for e in a.examples}
        if (
            a.study_id == b.study_id
            or a.raters != b.raters
            or not refs.isdisjoint(e.source_sha256 for e in b.examples)
            or {q.stratum for q in a.plan.quotas} != {q.stratum for q in b.plan.quotas}
        ):
            raise ValueError("incompatible_rounds")
        if self.minimum_sources < 2 or not 0 <= self.max_imbalance < self.minimum_sources:
            raise ValueError("invalid_control_rule")

    @property
    def fingerprint(self):
        return _digest(asdict(self))


@dataclass(frozen=True)
class ControlGrant:
    approved_protocol: str
    stimulus_sha256: str
    control_runs: tuple[str, str]
    scored_runs: tuple[str, str]
    approved_outcome: str | None = None


@dataclass(frozen=True)
class ControlResult:
    protocol_sha256: str
    evidence_sha256: str
    status: Literal["insufficient", "failed", "passed"]
    answers: int
    independent: int
    side_imbalance: int
    reference_imbalance: int

    @property
    def fingerprint(self):
        return _digest(asdict(self))


@dataclass(frozen=True)
class ControlTrial:
    store: Path
    database: Path
    protocol: ControlProtocol
    current: Callable[[], ControlGrant | None]

    def _grant(self) -> ControlGrant:
        grant = self.current()
        plan = self.protocol
        if (
            grant is None
            or grant.approved_protocol != plan.fingerprint
            or grant.stimulus_sha256 != plan.stimulus_sha256
        ):
            raise ValueError("control_unavailable")
        for p, runs in ((plan.controls, grant.control_runs), (plan.scored, grant.scored_runs)):
            if runs != (p.baseline_run_id, p.candidate_run_id) or len(set(runs)) != 2:
                raise ValueError("receipt_mismatch")
        return grant

    def _round(self, role: Literal["controls", "scored"]) -> AssignmentProtocol:
        # A rule or stimulus change must never inherit an earlier round's answers.
        study_id = f"{role}-{self.protocol.fingerprint}"
        return replace(
            getattr(self.protocol, role), study_id=study_id, seed=int(_digest(study_id), 16)
        )

    def collect(self) -> Assignments:
        grant = self._grant()
        p = self._round("controls")
        assigned = assign_trials(
            self.store, p, approved_sha256=p.protocol_sha256, receipt_ids=grant.control_runs
        )
        self._grant()
        return assigned

    def review(self) -> ControlResult:
        self._grant()
        result = self._result()
        self._grant()
        if self._result() != result:
            raise ValueError("control_not_approved")
        return result

    def _result(self) -> ControlResult:
        p = self._round("controls")
        name = sha256(p.study_id.encode()).hexdigest() + ".json"
        saved = _reopen(self.store / ".assignments" / name, p.protocol_sha256)
        assigned = Assignments(p, saved)
        sequences = {r: assigned.trials_for(r) for r in p.raters}
        identity = _digest([p.protocol_sha256, sequences])
        try:
            uri = self.database.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.execute("BEGIN")
                _check_assignment(db, p.study_id, identity)
                if _withdrawn(db, p.study_id):
                    raise ValueError("panel_withdrawn")
                rows = db.execute(
                    "SELECT rater, trial, choice FROM ratings WHERE study=? ORDER BY rater,trial",
                    (p.study_id,),
                ).fetchall()
        except sqlite3.Error:
            raise ValueError("ratings_unavailable") from None
        return _evaluate(self.protocol, assigned, identity, rows)

    def _approved(self, result: ControlResult) -> ControlGrant:
        grant = self._grant()
        if (
            result.status != "passed"
            or grant.approved_outcome != result.fingerprint
            or self._result() != result
        ):
            raise ValueError("control_not_approved")
        return grant

    def release(self) -> Assignments:
        result = self.review()
        p = self._round("scored")
        grant = self._approved(result)
        assigned = assign_trials(
            self.store, p, approved_sha256=p.protocol_sha256, receipt_ids=grant.scored_runs
        )
        self._approved(result)
        return assigned


def _evaluate(
    plan: ControlProtocol, assigned: Assignments, identity: str, rows: list
) -> ControlResult:
    p = assigned.protocol
    choices = {(r, t): c for r, t, c in rows}
    if len(choices) != len(rows) or any(
        r not in p.raters or c not in ("left", "right") for r, t, c in rows
    ):
        raise ValueError("invalid_progress")
    paired = {e.source_sha256 for e in p.examples}
    planned = len(paired)
    side = reference = 0
    for rater, layout in zip(p.raters, _layout(p), strict=True):
        answers = assigned.answers_for(rater)
        if [(a.example, a.candidate_side == "left") for a in answers] != [
            (p.examples[i], left) for i, left in layout
        ]:
            raise ValueError("assignment_mismatch")
        tokens = {t for r, t in choices if r == rater}
        answered = answers[: len(tokens)]
        if tokens != {a.token for a in answered}:
            raise ValueError("invalid_progress")
        paired.intersection_update(a.example.source_sha256 for a in answered)
        left = sum(choices[rater, a.token] == "left" for a in answered)
        candidate = sum(choices[rater, a.token] == a.candidate_side for a in answered)
        side = max(side, abs(2 * left - len(answered)))
        reference = max(reference, abs(2 * candidate - len(answered)))
    if len(paired) < plan.minimum_sources or len(paired) != planned:
        status = "insufficient"
    elif max(side, reference) > plan.max_imbalance:
        status = "failed"
    else:
        status = "passed"
    return ControlResult(
        plan.fingerprint,
        _digest([identity, rows]),
        status,
        len(rows),
        len(paired),
        side,
        reference,
    )
