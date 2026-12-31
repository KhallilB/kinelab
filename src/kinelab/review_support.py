"""Count approved recording groups only after the named measurement verifies."""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from .observations import ObservationPlan, ObservationRun
from .pairing import Identifier
from .regression import GroupedRun, Groups


class Grouping(BaseModel, frozen=True, strict=True, extra="forbid", hide_input_in_errors=True):
    check_id: Identifier
    approved: Groups
    baseline: GroupedRun
    candidate: GroupedRun


@dataclass(frozen=True)
class SourceSupport:
    grouping: Grouping
    authorize: Callable[[], Grouping | None]

    def count(
        self, plan: ObservationPlan, baseline: ObservationRun, candidate: ObservationRun
    ) -> int | None:
        grouping = self.grouping
        groups = dict(grouping.approved)
        if len(groups) != len(grouping.approved) or groups.keys() != plan.coverage.windows:
            return None
        for run, observed in ((grouping.baseline, baseline), (grouping.candidate, candidate)):
            if (
                len(run.groups) != len(groups)
                or dict(run.groups) != groups
                or run.model_dump(exclude={"groups"}) != observed.model_dump()
            ):
                return None
        return len(set(groups.values())) if self.allowed() else None

    def allowed(self) -> bool:
        try:
            return self.authorize() == self.grouping
        except Exception:  # noqa: BLE001 - Host errors can contain private identifiers.
            return False
