"""Host-only closure for a fixed panel. Keep the response export private."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from math import log, sqrt
from stat import S_ISDIR, S_ISREG
from statistics import mean
from typing import Literal

from pydantic.dataclasses import dataclass as validated

from .assignments import _STRICT, Assignments, _layout, _reopen
from .controls import ControlProtocol, ControlTrial, _digest
from .pairing import Identifier
from .publication import _publish
from .ratings import _check_assignment, _withdrawn

Endpoint = Literal["realism", "identification"]


@validated(frozen=True, config=_STRICT)
class AnalysisPlan:
    design: ControlProtocol
    endpoint: Endpoint
    labels: tuple[Identifier, ...] = ()

    def __post_init__(self):
        actual = {e.stratum.identity for e in self.design.scored.examples}
        if self.endpoint == "realism":
            if self.labels:
                raise ValueError("unexpected_labels")
        elif set(self.labels) != actual or len(self.labels) != len(actual) or len(actual) < 2:
            raise ValueError("invalid_roster")

    @property
    def protocol(self) -> ControlProtocol:
        """Approve this protocol before collecting either round."""
        key = _digest(["fixed-panel-v1", asdict(self)])
        return replace(self.design, scored=replace(self.design.scored, study_id=f"panel-{key}"))


@validated(frozen=True, config=_STRICT)
class Identification:
    """Only an explicit None is an abstention. It counts as incorrect."""

    rater: Identifier
    token: Identifier
    label: Identifier | None


@dataclass(frozen=True)
class StudyResult:
    """Preference fraction or identification accuracy, with truth rows in plan order."""

    endpoint: Endpoint
    export_sha256: str
    sources: int
    raters: int
    responses: int
    effect: float
    interval_95: tuple[float, float]
    confusion: tuple[tuple[int, ...], ...]
    abstentions: tuple[int, ...]
    uncertainty: str = "95% Hoeffding bound assuming independent sources for this fixed panel"


def _ratings(trial, study, identity):
    try:
        uri = trial.database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("BEGIN")
            _check_assignment(db, study, identity)
            return db.execute(
                "SELECT rater, trial, choice FROM ratings WHERE study=?", (study,)
            ).fetchall()
    except sqlite3.Error:
        raise ValueError("ratings_unavailable") from None


def _summarize(plan, assigned, choices, pin):
    by_source = defaultdict(list)
    counts = Counter()
    for rater in assigned.protocol.raters:
        for answer in assigned.answers_for(rater):
            choice = choices[rater, answer.token]
            if plan.endpoint == "realism":
                success = choice == answer.candidate_side
            else:
                truth = answer.example.stratum.identity
                counts[truth, choice] += 1
                success = choice == truth
            by_source[answer.example.source_sha256].append(success)
    # Each original contributes one bounded panel mean, regardless of frame reuse.
    effect = mean(mean(panel) for panel in by_source.values())
    radius = sqrt(log(40) / (2 * len(by_source)))
    labels = plan.labels
    return StudyResult(
        plan.endpoint,
        pin,
        len(by_source),
        len(assigned.protocol.raters),
        len(choices),
        effect,
        (max(0.0, effect - radius), min(1.0, effect + radius)),
        tuple(tuple(counts[t, c] for c in labels) for t in labels),
        tuple(counts[t, None] for t in labels),
    )


@dataclass(frozen=True)
class StudyAnalysis:
    plan: AnalysisPlan
    trial: ControlTrial

    @property
    def _path(self):
        study = self.plan.design.scored.study_id
        return self.trial.store / ".closed" / (_digest(study) + ".json")

    def _responses(self, study, identity, identifications):
        if self.plan.endpoint == "realism":
            if identifications is not None:
                raise ValueError("unexpected_identifications")
            rows = _ratings(self.trial, study, identity)
            if any(c not in ("left", "right") for _, _, c in rows):
                raise ValueError("invalid_choice")
            return rows
        if type(identifications) is not tuple or any(
            type(row) is not Identification
            or (row.label is not None and row.label not in self.plan.labels)
            for row in identifications
        ):
            raise ValueError("invalid_identifications")
        return [(row.rater, row.token, row.label) for row in identifications]

    def _snapshot(self, identifications):
        trial = self.trial
        if trial.protocol != self.plan.protocol:
            raise ValueError("plan_mismatch")
        outcome = trial.review()
        trial._approved(outcome)
        p = trial._round("scored")
        name = sha256(p.study_id.encode()).hexdigest() + ".json"
        saved = _reopen(trial.store / ".assignments" / name, p.protocol_sha256)
        assigned = Assignments(p, saved)
        expected = set()
        for rater, layout, sequence in zip(p.raters, _layout(p), saved.sequences, strict=True):
            if [(t.index, t.candidate_left) for t in sequence] != layout:
                raise ValueError("assignment_mismatch")
            expected.update((rater, t.token) for t in sequence)
        sequences = {r: assigned.trials_for(r) for r in p.raters}
        identity = _digest([p.protocol_sha256, sequences])
        rows = self._responses(p.study_id, identity, identifications)
        choices = {(r, t): c for r, t, c in rows}
        if (
            len(choices) != len(rows)
            or choices.keys() != expected
            or len(rows) != sum(map(len, sequences.values()))
        ):
            raise ValueError("incomplete_or_invalid_export")
        export = {
            "schema": "panel-export-v1",
            "protocol": trial.protocol.fingerprint,
            "control": outcome.fingerprint,
            "assignment": identity,
            "responses": sorted(rows),
        }
        payload = json.dumps(export, sort_keys=True).encode()
        trial._approved(outcome)
        return payload, assigned, choices, outcome

    def preview(self, *, identifications: tuple[Identification, ...] | None = None) -> str:
        """Give the operator the digest to compare with an independently verified export."""
        payload, *_ = self._snapshot(identifications)
        return sha256(payload).hexdigest()

    def close(
        self, *, approved_export: str, identifications: tuple[Identification, ...] | None = None
    ) -> StudyResult:
        payload, *_ = self._verified(approved_export, identifications)
        # Serialize publication with consent withdrawal across both storage formats.
        uri = self.trial.database.resolve().as_uri() + "?mode=rw"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if _withdrawn(db, self.trial._round("controls").study_id):
                    raise ValueError("panel_withdrawn")
                _publish(self._path, payload, conflict="already_closed")
        except sqlite3.Error:
            raise ValueError("ratings_unavailable") from None
        return self.reopen(approved_export=approved_export, identifications=identifications)

    def reopen(
        self, *, approved_export: str, identifications: tuple[Identification, ...] | None = None
    ) -> StudyResult:
        payload, assigned, choices, outcome = self._verified(approved_export, identifications)
        path = self._path
        try:
            if (
                not S_ISDIR(path.parent.lstat().st_mode)
                or not S_ISREG(path.lstat().st_mode)
                or path.read_bytes() != payload
            ):
                raise ValueError("closure_mismatch")
        except OSError:
            raise ValueError("closure_unavailable") from None
        result = _summarize(self.plan, assigned, choices, approved_export)
        self.trial._approved(outcome)
        return result

    def _verified(self, approved_export, identifications):
        snapshot = self._snapshot(identifications)
        if sha256(snapshot[0]).hexdigest() != approved_export:
            raise ValueError("export_mismatch")
        return snapshot
