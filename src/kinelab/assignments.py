"""Server-owned blind sequences for an approved sample and two verified runs."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from random import Random
from secrets import token_hex
from stat import S_ISDIR, S_ISREG
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as validated

from .balance import Example, StudyPlan, check_balance
from .pairing import Digest, Identifier
from .publication import PublicationError, _publish

_STRICT = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


@validated(frozen=True, config=_STRICT)
class AssignmentProtocol:
    study_id: Identifier
    plan: StudyPlan
    examples: tuple[Example, ...]
    raters: tuple[Identifier, Identifier]
    seed: int
    baseline_run_id: Identifier
    candidate_run_id: Identifier

    @property
    def protocol_sha256(self) -> str:
        canonical = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class Answer:
    token: str
    example: Example
    candidate_side: Literal["left", "right"]


_Token = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


@validated(frozen=True, config=_STRICT)
class _Trial:
    index: int
    candidate_left: bool
    token: _Token
    left: _Token
    right: _Token


@validated(frozen=True, config=_STRICT)
class _Saved:
    schema: Literal["assignments-v1"]
    protocol_sha256: Digest
    sequences: tuple[tuple[_Trial, ...], tuple[_Trial, ...]]


@validated(frozen=True, config=_STRICT)
class _Record:
    assignment: _Saved
    sha256: Digest


_RECORD = TypeAdapter(_Record)


def _checksum(saved: _Saved) -> str:
    return sha256(json.dumps(asdict(saved), sort_keys=True).encode()).hexdigest()


def _reopen(path: Path, approved_sha256: str) -> _Saved:
    try:
        if not S_ISDIR(path.parent.lstat().st_mode) or not S_ISREG(path.lstat().st_mode):
            raise ValueError
        data = path.read_bytes()
        record = _RECORD.validate_json(data)
    except (OSError, ValueError):
        raise ValueError("assignment_unavailable") from None
    saved = record.assignment
    if _checksum(saved) != record.sha256 or data != _RECORD.dump_json(record):
        raise ValueError("assignment_unavailable")
    if saved.protocol_sha256 != approved_sha256:
        raise ValueError("assignment_conflict")
    return saved


@dataclass(frozen=True)
class Assignments:
    """Keep this on the server. Share only trials_for the authenticated rater."""

    protocol: AssignmentProtocol
    _saved: _Saved

    def _sequence(self, rater: str) -> tuple[_Trial, ...]:
        if rater not in self.protocol.raters:
            raise ValueError("unknown_rater")
        return self._saved.sequences[self.protocol.raters.index(rater)]

    def trials_for(self, rater: str) -> tuple[dict[str, str], ...]:
        return tuple(
            {"token": t.token, "left": t.left, "right": t.right} for t in self._sequence(rater)
        )

    def answers_for(self, rater: str) -> tuple[Answer, ...]:
        return tuple(
            Answer(
                t.token,
                self.protocol.examples[t.index],
                "left" if t.candidate_left else "right",
            )
            for t in self._sequence(rater)
        )


def _layout(protocol: AssignmentProtocol):
    rng = Random(protocol.seed)
    groups = {}
    seen = set()
    for i, example in enumerate(protocol.examples):
        if example.source_sha256 in seen:
            continue
        seen.add(example.source_sha256)
        groups.setdefault((example.stratum, example.group), []).append(i)
    left = rng.choice((True, False))
    pairs = []
    for indices in groups.values():
        rng.shuffle(indices)
        for index in indices:
            pairs.append((index, left))
            left = not left
    opposite = [(index, not side) for index, side in pairs]
    rng.shuffle(pairs)
    rng.shuffle(opposite)
    return pairs, opposite


def assign_trials(
    store: Path,
    protocol: AssignmentProtocol,
    *,
    approved_sha256: str,
    receipt_ids: tuple[str, str],
) -> Assignments:
    """Supply the independently approved digest and verified baseline and candidate IDs."""
    if protocol.protocol_sha256 != approved_sha256:
        raise ValueError("approval_mismatch")
    if (
        receipt_ids != (protocol.baseline_run_id, protocol.candidate_run_id)
        or len(set(receipt_ids)) != 2
    ):
        raise ValueError("receipt_mismatch")
    if len(set(protocol.raters)) != 2:
        raise ValueError("duplicate_rater")
    balance = check_balance(protocol.plan, protocol.examples)
    if not balance.feasible or any(
        supply.distinct != supply.requested
        for row in balance.rows
        for supply in (row.study, row.control)
    ):
        raise ValueError("unbalanced_sample")

    path = store / ".assignments" / (sha256(protocol.study_id.encode()).hexdigest() + ".json")
    if path.exists():
        return Assignments(protocol, _reopen(path, approved_sha256))
    sequences = tuple(
        tuple(_Trial(i, side, token_hex(16), token_hex(16), token_hex(16)) for i, side in rows)
        for rows in _layout(protocol)
    )
    saved = _Saved("assignments-v1", approved_sha256, sequences)
    try:
        record = _Record(saved, _checksum(saved))
        _publish(path, _RECORD.dump_json(record), conflict="assignment_exists")
    except PublicationError as exc:
        if str(exc) != "assignment_exists":
            raise
        saved = _reopen(path, approved_sha256)
    return Assignments(protocol, saved)
