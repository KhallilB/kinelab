"""Resume a host-approved sequence of synthetic samples from their saved receipts."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .preview import ExperimentPreview, Plan, _fingerprint
from .recovery import HostState, Recovery, recover_sample


@dataclass(frozen=True)
class Shard:
    job_id: str
    service: ExperimentPreview
    plan: Plan


@dataclass(frozen=True)
class Batch:
    store: Path
    shards: tuple[Shard, ...]

    def __post_init__(self) -> None:
        if not self.store.is_absolute() or type(self.shards) is not tuple or not self.shards:
            raise ValueError("invalid_batch")
        seen = set()
        for shard in self.shards:
            key = shard.job_id
            if type(key) is not str or not key.strip() or key in seen:
                raise ValueError("invalid_batch")
            seen.add(key)

    @property
    def fingerprint(self) -> str:
        return _fingerprint(
            {
                "store": str(self.store),
                "shards": [(item.job_id, item.plan.fingerprint) for item in self.shards],
            }
        )

    def resume(
        self,
        *,
        is_approved: Callable[[str], bool],
        host_state: Callable[[str], HostState],
    ) -> Iterator[Recovery]:
        """Retain the original fingerprint and host states across restarts."""
        fingerprint = self.fingerprint
        keys = {item.plan.fingerprint for item in self.shards}

        def approved(key: str) -> bool:
            return key in keys and is_approved(fingerprint) is True

        def recover(item: Shard, *, replay: bool) -> Recovery:
            def state() -> HostState:
                current = host_state(item.job_id)
                # A lost claim must never turn a checkpoint check into a fresh launch.
                return "completed" if replay and current == "ready" else current

            return recover_sample(
                item.service,
                item.plan,
                store=self.store,
                job_id=item.job_id,
                is_approved=approved,
                host_state=state,
            )

        for index, item in enumerate(self.shards):
            # A yield can suspend the batch while any source or parent changes.
            projects = {
                shard.service.validate_execution(shard.plan, approved).selection.project
                for shard in self.shards
            }
            if len(projects) != 1:
                raise ValueError("invalid_batch")
            for previous in self.shards[:index]:
                checked = recover(previous, replay=True)
                if checked.state != "verified":
                    yield checked
                    return
            result = recover(item, replay=False)
            yield result
            if result.state != "verified":
                return
