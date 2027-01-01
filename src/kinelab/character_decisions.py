"""Host-owned character decisions on a verified comparison."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal

from pydantic import BaseModel, Field, NonNegativeInt, TypeAdapter, field_validator

from .character_cohort import CharacterComparison, Transition
from .pairing import Digest, Identifier
from .publication import PublicationError, _publish

_Revision = Callable[[], int | None]


class CharacterDecision(
    BaseModel, frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
):
    version: Literal["character-decision-v1"] = "character-decision-v1"
    scope: Identifier
    reviewer: Identifier
    character: Identifier
    original: Digest
    parent: Digest | None
    transition: Transition
    choice: Literal["Keep", "Revise", "Discard"]
    note: str = Field(min_length=1, max_length=240)
    previous: Digest | None
    revision: NonNegativeInt

    @field_validator("note")
    @classmethod
    def printable(cls, value):
        if not value.isprintable() or not value.strip():
            raise ValueError
        return value

    @property
    def reference(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class _Receipt(BaseModel, strict=True, extra="forbid"):
    decision: CharacterDecision
    reference: Digest


class _Refused(ValueError):
    pass


def _require(ok):
    if not ok:
        raise _Refused("decision_unavailable")


def _generation(revision):
    value = revision()
    _require(type(value) is int and value >= 0)
    return value


@contextmanager
def _access(revision):
    try:
        initial = _generation(revision)
        yield initial
        _require(initial == _generation(revision))
    except _Refused:
        raise
    except Exception:  # noqa: BLE001 - Do not expose host errors or file names.
        raise _Refused("decision_unavailable") from None


def _verify(source, item):
    _require(source.status == "measured" and source.coverage.status == "matched")
    _require(
        (source.character, source.original, source.parent)
        == (item.character, item.original, item.parent)
    )
    _require(source.draft == item.transition.citation.draft)
    _require(source.reopen(item.transition.citation) == item.transition)


def _neighbors(source: CharacterComparison, selected: Transition) -> tuple[Transition, ...]:
    target = selected.citation
    before = after = None
    for row in source.transitions:
        cite = row.citation
        if (
            cite.source_id != target.source_id
            or cite.recording_id != target.recording_id
            or cite.measurement != target.measurement
            or cite.plan != target.plan
            or cite.draft != target.draft
            or cite.point != target.point
        ):
            continue
        if cite.samples[1] == target.samples[0] and cite.ticks[1] == target.ticks[0]:
            before = row
        if cite.samples[0] == target.samples[1] and cite.ticks[0] == target.ticks[1]:
            after = row
    return tuple(row for row in (before, after) if row is not None)


@dataclass(frozen=True)
class CharacterDecisions:
    """Bind one private comparison to a host-authenticated reviewer and permission revision."""

    root: Path
    scope: str
    reviewer: str
    source: Callable[[], CharacterComparison]
    revision: _Revision

    def __post_init__(self):
        for value in (self.scope, self.reviewer):
            TypeAdapter(Identifier).validate_python(value, strict=True)

    @property
    def _directory(self):
        return self.root / ("decisions-" + sha256(self.scope.encode()).hexdigest())

    def _records(self):
        directory = self._directory
        try:
            _require(S_ISDIR(directory.lstat().st_mode))
        except FileNotFoundError:
            return ()
        records = []
        previous = None
        for i, path in enumerate(sorted(directory.glob("*.json"))):
            _require(path.name == f"{i:016}.json" and S_ISREG(path.lstat().st_mode))
            data = path.read_bytes()
            receipt = _Receipt.model_validate_json(data)
            item = receipt.decision
            _require(
                receipt.model_dump_json().encode() == data
                and receipt.reference == item.reference
            )
            _require(item.scope == self.scope and item.previous == previous)
            records.append(item)
            previous = item.reference
        return tuple(records)

    def _snapshot(self):
        records = self._records()
        source = self.source()
        for item in records:
            _verify(source, item)
        return records, source

    def prepare(self, transition: Transition, *, choice: str, note: str) -> CharacterDecision:
        with _access(self.revision) as revision:
            records, source = self._snapshot()
            try:
                pending = CharacterDecision(
                    scope=self.scope,
                    reviewer=self.reviewer,
                    character=source.character,
                    original=source.original,
                    parent=source.parent,
                    transition=transition,
                    choice=choice,
                    note=note,
                    previous=records[-1].reference if records else None,
                    revision=revision,
                )
            except ValueError:
                raise _Refused("invalid_decision") from None
            _verify(source, pending)
            return pending

    def history(self) -> tuple[CharacterDecision, ...]:
        with _access(self.revision):
            return self._snapshot()[0]

    def save(self, pending: CharacterDecision) -> CharacterDecision:
        with _access(self.revision) as revision:
            item = CharacterDecision.model_validate_json(pending.model_dump_json())
            _require(item.scope == self.scope and item.reviewer == self.reviewer)
            records, source = self._snapshot()
            _verify(source, item)
            if item in records:
                return item
            _require(revision == item.revision)
            if item.previous != (records[-1].reference if records else None):
                raise _Refused("stale_decision")
            payload = (
                _Receipt(decision=item, reference=item.reference).model_dump_json().encode()
            )
            _require(revision == _generation(self.revision))
            try:
                _publish(
                    self._directory / f"{len(records):016}.json",
                    payload,
                    conflict="stale_decision",
                )
            except PublicationError as exc:
                if str(exc) != "stale_decision":
                    raise
                if item not in self._records():
                    raise _Refused("stale_decision") from None
            return item

    def _read(self, reference):
        with _access(self.revision) as revision:
            item = next(r for r in self._records() if r.reference == reference)
            source = self.source()
            _verify(source, item)
            return revision, item, source

    def reopen(self, reference: str) -> CharacterDecision:
        return self._read(reference)[1]

    def share(self, reference: str, permission: _Revision):
        """Give chat only this reader. Revoke it on any permission or grant change."""
        with _access(permission) as approved:
            generation, saved, _ = self._read(reference)
            _require(saved.reviewer == self.reviewer)

        def read():
            with _access(permission) as current:
                _require(current == approved)
                revision, item, source = self._read(reference)
                _require(revision == generation)
                return item, _neighbors(source, item.transition)

        return read
