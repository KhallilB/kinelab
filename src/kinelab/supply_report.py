"""Read-only study supply for a host-authorized owner."""

from collections.abc import Callable
from secrets import token_urlsafe

from .studies.supply import Counts, Group, SupplyReport, supply_report

__all__ = ["Counts", "Group", "SupplyReport", "serve", "supply_report"]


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
