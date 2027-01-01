"""Read-only study supply for a host-authorized owner."""

from collections import Counter
from collections.abc import Callable, Iterable
from secrets import token_urlsafe
from typing import Literal

from pydantic import BaseModel

from .balance import BalanceRow, Example, Stratum, StudyPlan, Supply, check_balance


class _Record(BaseModel, frozen=True, extra="forbid", strict=True):
    pass


class Counts(_Record):
    requested: int
    eligible: int
    independent: int
    repeated: int
    unmatched: int
    missing: int


class Group(_Record):
    group: int
    stratum: Stratum
    study: Counts
    control: Counts
    overused_sources: int
    issues: tuple[str, ...]
    next_step: str


class SupplyReport(_Record):
    version: Literal["study-supply-v1"] = "study-supply-v1"
    status: Literal["blocked", "review"]
    launch_allowed: Literal[False] = False
    zero_reference: Literal["block", "exact"]
    groups: tuple[Group, ...]
    unplanned: int
    next_step: str
    mean_tolerance: int | float
    dispersion_tolerance: int | float
    max_uses_per_source: int

    def text(self) -> str:
        lines = [f"Study {self.status}. No launch or assignment."]
        for row in self.groups:
            key = row.stratum
            lines.append(f"Group {row.group} {key.role} {key.identity} {key.action}")
            for name, pool in (("study", row.study), ("control", row.control)):
                lines.append(
                    f"{name} {pool.independent} of {pool.requested}, missing {pool.missing}"
                )
        lines.append(self.next_step)
        lines.append(
            f"Limits for mean {self.mean_tolerance}, variation {self.dispersion_tolerance}, "
            f"zero reference {self.zero_reference}, uses per source {self.max_uses_per_source}. "
            f"Unplanned rows {self.unplanned}."
        )
        for row in self.groups:
            lines.append(
                f"Group {row.group} overused sources {row.overused_sources}. {' '.join(row.issues)}".rstrip()
            )
            for name, pool in (("study", row.study), ("control", row.control)):
                lines.append(
                    f"{name} eligible {pool.eligible}, repeated {pool.repeated}, unmatched {pool.unmatched}"
                )
            if row.next_step != self.next_step:
                lines.append(row.next_step)
        return "\n".join(lines)


def _target(row: BalanceRow, plan: StudyPlan) -> str:
    key = row.stratum
    name = f"{key.role} {key.identity} {key.action}"
    for pool, count in (("study", row.study), ("control", row.control)):
        if count.missing:
            target = f"Collect {count.missing} independent {pool} recordings for {name}."
            if "shared_source" in row.issues:
                return target + " Replace shared recordings in one pool and recheck both."
            return target + " Keep the pools separate and recheck."
    if "shared_source" in row.issues:
        return f"Replace shared recordings for {name} with independent sources."
    if "conflicting_source" in row.issues:
        return f"Verify conflicting measurements for {name} before matching."
    if row.overused_sources:
        return f"Replace excess uses for {name} with independent recordings."
    if plan.zero_reference == "block":
        if "zero_dispersion" in row.issues:
            return f"Collect controls with nonzero variation for {name} and recheck the match."
        if "zero_mean" in row.issues:
            return f"Collect controls with a nonzero mean for {name} and recheck the match."
    if row.issues:
        return f"Collect replacements for {name} matching the control mean and variation. Recheck the approved limits."
    return f"Review the matched recordings for {name}."


def _counts(pool: Supply, unmatched: int) -> Counts:
    return Counts(
        requested=pool.requested,
        eligible=pool.distinct + pool.repeated,
        independent=pool.distinct,
        repeated=pool.repeated,
        unmatched=unmatched,
        missing=pool.missing,
    )


def supply_report(
    plan: StudyPlan, examples: Iterable[Example], *, unmatched: Iterable[Example] = ()
) -> SupplyReport:
    """Pass failed matches separately from the eligible examples."""
    balance = check_balance(plan, examples)
    rejected = Counter((e.stratum, e.group) for e in unmatched)
    groups = []
    next_step = None
    for index, row in enumerate(balance.rows, 1):
        target = _target(row, plan)
        if not next_step and (
            row.study.missing or row.control.missing or row.issues or row.overused_sources
        ):
            next_step = target
        groups.append(
            Group(
                group=index,
                stratum=row.stratum,
                study=_counts(row.study, rejected.pop((row.stratum, "study"), 0)),
                control=_counts(row.control, rejected.pop((row.stratum, "control"), 0)),
                overused_sources=row.overused_sources,
                issues=row.issues,
                next_step=target,
            )
        )
    unplanned = balance.unplanned + rejected.total()
    if unplanned and not next_step:
        next_step = "Check the unplanned examples against the approved roster."
    return SupplyReport(
        status="review" if balance.feasible and not unplanned else "blocked",
        groups=tuple(groups),
        unplanned=unplanned,
        zero_reference=plan.zero_reference,
        max_uses_per_source=plan.max_uses_per_source,
        mean_tolerance=plan.mean_tolerance,
        dispersion_tolerance=plan.dispersion_tolerance,
        next_step=next_step or "Review the balanced sample before assigning trials.",
    )


async def serve(report: SupplyReport, is_owner: Callable[[], bool]) -> None:
    """The host binds the owner check to this exact snapshot and connection."""
    from mcp import stdio_server, types
    from mcp.server import Server

    reference = None
    tool = types.Tool(
        name="study_supply",
        description="Read both shortages. For one group, pass its number and the returned turn_ref. No assignments.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "group": {"type": "integer", "minimum": 1},
                "turn_ref": {"type": "string"},
            },
        },
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )

    def allowed():
        nonlocal reference
        try:
            authorized = is_owner() is True
        except Exception:  # noqa: BLE001 - Never expose host errors to the client.
            authorized = False
        if not authorized:
            reference = None
        return authorized

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[tool] if allowed() else [])

    async def call_tool(ctx, params):
        nonlocal reference
        denied = types.CallToolResult(
            is_error=True,
            content=[types.TextContent(text="Unavailable. Check the current owner session.")],
        )
        if not allowed() or params.name != tool.name:
            return denied
        args = params.arguments or {}
        selected = report
        if args:
            number = args.get("group")
            if (
                args.keys() != {"group", "turn_ref"}
                or reference is None
                or args["turn_ref"] != reference
                or type(number) is not int
                or number < 1
            ):
                return denied
            matches = [row for row in report.groups if row.group == number]
            if len(matches) != 1:
                return denied
            row = matches[0]
            selected = report.model_copy(update={"groups": (row,), "next_step": row.next_step})
        elif reference is None:
            reference = token_urlsafe()
        result = types.CallToolResult(
            content=[types.TextContent(text=selected.text())],
            structured_content=selected.model_dump(mode="json") | {"turn_ref": reference},
        )
        return result if allowed() else denied

    server = Server("kinelab", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())
