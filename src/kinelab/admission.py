"""Admission for a trusted, versioned source catalog and a single local caller."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass as validated

from .pairing import Digest, Identifier

_PROVIDER_ERRORS = (OSError, LookupError, ValueError, RuntimeError)


class AdmissionError(ValueError):
    """The requested inputs cannot be used under the current policy."""


@validated(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class Source:
    id: Identifier
    sha256: Digest
    purposes: frozenset[Identifier]
    participants: frozenset[Identifier]
    split: Identifier
    parents: tuple[Identifier, ...]


@validated(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class Policy:
    revision: Identifier
    participants: frozenset[Identifier]
    sources: tuple[Source, ...]


@dataclass(frozen=True)
class Inventory:
    revision: str
    required: tuple[str, ...]
    purpose: str
    split: str
    sources: tuple[Source, ...]


class Admission:
    """Use stable providers for each call. Rechecking cannot lock concurrent writers."""

    def __init__(self, current_policy: Callable[[], Policy], identify: Callable[[str], str]):
        self._load_policy = current_policy
        self._identify = identify
        self._last: Inventory | None = None

    @property
    def last_approved(self) -> Inventory | None:
        return self._last

    def approve(self, required: tuple[str, ...], purpose: str, split: str) -> Inventory:
        policy = self._current()
        sources = _authorize(policy, required, purpose, split)
        self._verify(policy, sources)
        # Recheck parents after identifying their descendants.
        self._verify(policy, reversed(sources))
        self._last = Inventory(policy.revision, required, purpose, split, sources)
        return self._last

    def use(self, inventory: Inventory, reader: Callable[[str], bytes]) -> tuple[bytes, ...]:
        if inventory is not self._last or inventory is None:
            raise AdmissionError("unapproved_inventory")
        policy = self._current()
        if policy.revision != inventory.revision:
            raise AdmissionError("stale_policy")
        sources = _authorize(policy, inventory.required, inventory.purpose, inventory.split)
        if sources != inventory.sources:
            raise AdmissionError("stale_policy")
        self._verify(policy, sources)

        expected = {item.id: item.sha256 for item in sources}
        contents = []
        for name in inventory.required:
            self._check_policy(policy)
            data = _read(reader, name)
            if type(data) is not bytes or sha256(data).hexdigest() != expected[name]:
                raise AdmissionError("stale_input")
            contents.append(data)
        self._verify(policy, reversed(sources))
        return tuple(contents)

    def _current(self) -> Policy:
        try:
            policy = self._load_policy()
        except _PROVIDER_ERRORS:
            raise AdmissionError("unavailable_policy") from None
        if not isinstance(policy, Policy):
            raise AdmissionError("unavailable_policy")
        return policy

    def _check_policy(self, policy: Policy) -> None:
        if self._current() != policy:
            raise AdmissionError("stale_policy")

    def _verify(self, policy: Policy, sources: Iterable[Source]) -> None:
        for item in sources:
            self._check_policy(policy)
            if _read(self._identify, item.id) != item.sha256:
                raise AdmissionError("stale_input")
        self._check_policy(policy)


def _read[T](read: Callable[[str], T], name: str) -> T:
    try:
        return read(name)
    except _PROVIDER_ERRORS:
        raise AdmissionError("unavailable_input") from None


def _authorize(
    policy: Policy, required: tuple[str, ...], purpose: str, split: str
) -> tuple[Source, ...]:
    if (
        type(required) is not tuple
        or not required
        or not all(type(name) is str for name in required)
        or len(set(required)) != len(required)
        or type(purpose) is not str
        or type(split) is not str
    ):
        raise AdmissionError("invalid_request")
    catalog = {item.id: item for item in policy.sources}
    if len(catalog) != len(policy.sources):
        raise AdmissionError("duplicate_source")

    # Finish parents first so shared ancestors need only one identity check per pass.
    approved: dict[str, Source] = {}
    visiting: set[str] = set()
    pending = [(name, False) for name in reversed(required)]
    while pending:
        name, finish = pending.pop()
        if name in approved:
            continue
        item = catalog.get(name)
        if item is None:
            raise AdmissionError("unknown_source")
        if finish:
            visiting.remove(name)
            approved[name] = item
            continue
        if name in visiting:
            raise AdmissionError("cyclic_provenance")
        if purpose not in item.purposes:
            raise AdmissionError("restricted_purpose")
        if item.split != split:
            raise AdmissionError("wrong_split")
        if not item.participants or not item.participants <= policy.participants:
            raise AdmissionError("unknown_participant")
        visiting.add(name)
        pending.append((name, True))
        pending.extend((parent, False) for parent in item.parents)
    return tuple(approved.values())
