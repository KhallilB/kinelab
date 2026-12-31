"""Extract approved training windows from fixed, digest-pinned exports."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .admission import Admission, AdmissionError, Policy
from .capability import export_windows
from .pool import (
    FamilyCount,
    FrozenPool,
    TrainingPool,
    Window,
    _catalog,
    _provider,
    _Request,
    _select,
)
from .quality import check_quality


@dataclass(frozen=True)
class Interval:
    interval: str
    digest: str
    window: Window
    outcome: Literal["eligible", "quality_excluded", "duplicate"]


@dataclass(frozen=True)
class MiningReport:
    windows: tuple[Window, ...]
    intervals: tuple[Interval, ...]
    families: tuple[FamilyCount, ...]
    inventory: FrozenPool | None


class MiningJob:
    """The host supplies canonical recording groups and frame counts for requested exports."""

    def __init__(
        self,
        current_policy: Callable[[], Policy],
        identify: Callable[[str], str],
        *,
        groups: dict[str, str],
        frame_counts: dict[str, int],
        minimums: dict[str, int],
    ):
        request = _Request(groups=groups, windows=(), minimums=minimums)
        if any(value <= 0 for value in request.minimums.values()):
            raise AdmissionError("invalid_minimum")
        if not frame_counts or any(type(n) is not int or n <= 0 for n in frame_counts.values()):
            raise AdmissionError("invalid_frame_count")
        policy = _provider("unavailable_policy", current_policy)
        if not isinstance(policy, Policy):
            raise AdmissionError("unavailable_policy")
        self._bindings = _catalog(policy, request.groups)
        self._request = request
        self._frames = frame_counts.copy()

        def pinned() -> Policy:
            if _provider("unavailable_policy", current_policy) != policy:
                raise AdmissionError("stale_policy")
            return policy

        self._policy = pinned
        self._identify = lambda name: _provider("unavailable_input", identify, name)
        self._inventory = Admission(pinned, self._identify).approve(
            tuple(self._frames), "train", "train"
        )

    def run(self, reader: Callable[[str], bytes]) -> MiningReport:
        def read(name: str) -> bytes:
            return _provider("unavailable_input", reader, name)

        gate = Admission(self._policy, self._identify)
        self._recheck(gate)
        rows = []
        for name in self._inventory.required:
            inventory = gate.approve((name,), "train", "train")
            windows = export_windows(gate, inventory, read, provider="cut", version="v1")
            for key, window in windows.items():
                if window.plan.start_frame < 0 or window.plan.end_frame > self._frames[name]:
                    raise ValueError("invalid_source_time")
                rows.append((key, window))

        request = self._request.model_copy(
            update={"windows": tuple(window for _, window in rows)}
        )
        result = TrainingPool(self._policy, self._identify).freeze(
            request.groups, request.windows, request.minimums
        )
        if result.inventory:
            selected = result.inventory.windows
        else:
            # A shortage withholds the inventory, but researchers still need the usable rows.
            selected, _ = _select(request, self._bindings)

        remaining = set(selected)
        intervals = []
        for key, window in rows:
            if window in remaining:
                outcome = "eligible"
                remaining.remove(window)
            elif (
                check_quality(window.plan, window.visibility, window.readings).status
                != "passed"
            ):
                outcome = "quality_excluded"
            else:
                outcome = "duplicate"
            intervals.append(
                Interval(key, self._bindings[window.source].digest, window, outcome)
            )

        self._recheck(gate)
        return MiningReport(selected, tuple(intervals), result.families, result.inventory)

    def _recheck(self, gate: Admission) -> None:
        if gate.approve(self._inventory.required, "train", "train") != self._inventory:
            raise AdmissionError("stale_inventory")
