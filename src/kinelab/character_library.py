"""Rebuild a reviewer's character library from independently pinned decision books."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field

from .character_cohort import compare_character
from .character_decisions import CharacterDecision, CharacterDecisions, _access, _SharedChoice
from .profile_proposals import Goal, ProposalContext, ProposalRequest, request_proposals


def _require(ok):
    if not ok:
        raise ValueError("version_unavailable")


def _encode(history):
    return tuple(item.model_dump_json().encode() for item in history)


@dataclass(frozen=True)
class ReviewedVersion:
    """The host supplies the current comparison inputs and an independent receipt head."""

    book: CharacterDecisions
    context: ProposalContext
    head: str
    _settings: tuple = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "_settings", tuple(sorted(self.context.settings.items())))

    def _check_current(self):
        _require(self.book._records()[-1].reference == self.head)
        _require(tuple(sorted(self.context.settings.items())) == self._settings)

    def _history(self):
        records, source = self.book._snapshot()
        _require(records and records[-1].reference == self.head)
        ctx = self.context
        _require(
            source
            == compare_character(
                ctx.plan, ctx.original, ctx.parent, approved=ctx.plan.fingerprint
            )
        )
        return records


@dataclass(frozen=True)
class CharacterLibrary:
    project: str
    character: str
    original: str
    reviewer: str
    versions: tuple[ReviewedVersion, ...]

    @contextmanager
    def _read(self, shared=None):
        try:
            with ExitStack() as access:
                scopes = set()
                drafts = {self.original}
                history = []
                kept = {}
                for version in self.versions:
                    book, ctx = version.book, version.context
                    access.enter_context(_access(book.revision))
                    _require(book.reviewer == self.reviewer and book.scope not in scopes)
                    scopes.add(book.scope)
                    _require(ctx.original.appearance == self.original)
                    _require(ctx.parent.appearance not in drafts)
                    drafts.add(ctx.parent.appearance)
                    profile = ctx.plan.motions[0].intervals[0].profile
                    _require(
                        profile.project == self.project and profile.subject == self.character
                    )
                    records = version._history()
                    history.extend(records)
                    owner = next(
                        (r for r in reversed(records) if r.reviewer == self.reviewer), None
                    )
                    if owner and owner.choice == "Keep":
                        kept[owner.reference] = (owner, ctx)
                yield tuple(history), kept
            if shared is not None:
                _require(shared.current())
            # Permission callbacks may append a newer decision.
            self.check_heads()
        except Exception:  # noqa: BLE001 - Source and permission failures stay private.
            raise ValueError("version_unavailable") from None

    def check_heads(self):
        try:
            for version in self.versions:
                version._check_current()
        except (OSError, IndexError, ValueError):
            raise ValueError("version_unavailable") from None

    def kept(self) -> tuple[CharacterDecision, ...]:
        with self._read() as (_, kept):
            return tuple(item for item, _ in kept.values())

    def export_history(self) -> tuple[bytes, ...]:
        with self._read() as (history, _):
            return _encode(history)

    def verify_history(self, records: tuple[bytes, ...]) -> tuple[CharacterDecision, ...]:
        with self._read() as (history, _):
            _require(records == _encode(history))
            return history

    def request(self, reference: str, request_id: str, goal: Goal) -> ProposalRequest:
        with self._read() as (_, kept):
            _, ctx = kept[reference]
            return request_proposals(ctx, request_id, goal)

    @contextmanager
    def _shared(self, shared):
        with self._read(shared) as (_, kept):
            item, _ = shared()
            owner, ctx = kept[item.reference]
            _require(owner == item)
            yield owner, ctx

    def shared(self, shared: _SharedChoice) -> CharacterDecision:
        with self._shared(shared) as (owner, _):
            return owner

    def shared_request(
        self, shared: _SharedChoice, request_id: str, goal: Goal
    ) -> ProposalRequest:
        with self._shared(shared) as (_, ctx):
            return request_proposals(ctx, request_id, goal)
