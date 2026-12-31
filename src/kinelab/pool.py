"""Freeze training candidates supplied by a trusted host before mining."""

from collections import Counter
from collections.abc import Callable
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, Field

from .admission import Admission, AdmissionError, Policy, _authorize
from .pairing import Digest, Identifier
from .quality import QualityPlan, Reading, Visibility, check_quality


class _Model(BaseModel, strict=True, extra="forbid", frozen=True, hide_input_in_errors=True):
    pass


class Window(_Model):
    source: Identifier
    family: Identifier
    plan: QualityPlan
    visibility: tuple[Visibility, ...]
    readings: tuple[Reading, ...]


class FamilyCount(_Model):
    family: Identifier
    required: int
    usable: int
    duplicates: int
    quality_excluded: int
    shortage: int


class Binding(_Model):
    source: Identifier
    group: Identifier
    digest: Digest
    split: Literal["train", "validation", "locked"]
    subjects: tuple[Identifier, ...]
    purposes: tuple[Identifier, ...]
    parents: tuple[Identifier, ...]


class FrozenPool(_Model):
    version: Literal["training-pool-v1"]
    purpose: Literal["train"]
    revision: Identifier
    catalog: tuple[Binding, ...]
    windows: tuple[Window, ...]
    families: tuple[FamilyCount, ...]

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class PoolResult(_Model):
    families: tuple[FamilyCount, ...]
    inventory: FrozenPool | None


def _provider[T, **P](
    code: str, callback: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> T:
    try:
        return callback(*args, **kwargs)
    except Exception:  # noqa: BLE001
        raise AdmissionError(code) from None


class TrainingPool:
    """Use stable host providers and one canonical frame range per recording group."""

    def __init__(self, current_policy: Callable[[], Policy], identify: Callable[[str], str]):
        self._current = current_policy
        self._identify = identify
        self._last: FrozenPool | None = None

    @property
    def last_approved(self) -> FrozenPool | None:
        return self._last

    def freeze(
        self, groups: dict[str, str], windows: tuple[Window, ...], minimums: dict[str, int]
    ) -> PoolResult:
        request = _Request(groups=groups, windows=windows, minimums=minimums)
        policy = _provider("unavailable_policy", self._current)
        if not isinstance(policy, Policy):
            raise AdmissionError("unavailable_policy")
        bindings = _catalog(policy, request.groups)
        candidates = tuple(dict.fromkeys(item.source for item in request.windows))
        if candidates:
            _authorize(policy, candidates, "train", "train")
        selected, counts = _select(request, bindings)
        if any(item.shortage for item in counts):
            return PoolResult(families=counts, inventory=None)

        def pinned_policy() -> Policy:
            if _provider("unavailable_policy", self._current) != policy:
                raise AdmissionError("stale_policy")
            return policy

        gate = Admission(
            pinned_policy, lambda name: _provider("unavailable_input", self._identify, name)
        )
        required = tuple(dict.fromkeys(item.source for item in selected))
        gate.approve(required, "train", "train")
        frozen = FrozenPool(
            version="training-pool-v1",
            purpose="train",
            revision=policy.revision,
            catalog=tuple(bindings.values()),
            windows=selected,
            families=counts,
        )
        self._last = frozen
        return PoolResult(families=counts, inventory=frozen)


class _Request(_Model):
    groups: dict[Identifier, Identifier]
    windows: tuple[Window, ...]
    minimums: dict[Identifier, int] = Field(min_length=1)


def _catalog(policy: Policy, groups: dict[str, str]) -> dict[str, Binding]:
    sources = {source.id: source for source in policy.sources}
    if len(sources) != len(policy.sources) or sources.keys() != groups.keys():
        raise AdmissionError("invalid_catalog")
    bindings = {}
    owners = {}
    aliases = {}
    for name, source in sorted(sources.items()):
        group = groups[name]
        if not source.participants or not source.participants <= policy.participants:
            raise AdmissionError("unknown_participant")
        for parent in source.parents:
            if parent not in sources or sources[parent].split != source.split:
                raise AdmissionError("split_conflict")
            if not sources[parent].participants <= source.participants:
                raise AdmissionError("missing_participant")
        keys = [("group", group), *(("subject", actor) for actor in source.participants)]
        for key in keys:
            if owners.setdefault(key, source.split) != source.split:
                raise AdmissionError("split_conflict")
        identity = (group, source.split, source.participants, source.purposes, source.parents)
        if aliases.setdefault(source.sha256, identity) != identity:
            raise AdmissionError("alias_conflict")
        bindings[name] = Binding(
            source=name,
            group=group,
            digest=source.sha256,
            split=source.split,
            subjects=tuple(sorted(source.participants)),
            purposes=tuple(sorted(source.purposes)),
            parents=source.parents,
        )
    return bindings


def _select(
    request: _Request, bindings: dict[str, Binding]
) -> tuple[tuple[Window, ...], tuple[FamilyCount, ...]]:
    if any(required <= 0 for required in request.minimums.values()):
        raise AdmissionError("invalid_minimum")
    distinct = {}
    duplicates = Counter()
    excluded = Counter()
    usable = Counter()
    for window in request.windows:
        source = bindings[window.source]
        if window.family not in request.minimums:
            raise AdmissionError("unexpected_family")
        plan = window.plan
        if tuple(sorted(plan.actors)) != source.subjects:
            raise AdmissionError("participant_mismatch")
        quality = check_quality(plan, window.visibility, window.readings)
        if quality.status != "passed":
            excluded[window.family] += 1
            continue
        key = (window.family, source.group, plan.start_frame, plan.end_frame)
        if key in distinct:
            duplicates[window.family] += 1
            continue
        distinct[key] = window
        usable[window.family] += 1

    counts = tuple(
        FamilyCount(
            family=name,
            required=minimum,
            usable=usable[name],
            duplicates=duplicates[name],
            quality_excluded=excluded[name],
            shortage=max(0, minimum - usable[name]),
        )
        for name, minimum in sorted(request.minimums.items())
    )
    return tuple(distinct.values()), counts
