"""Read one host-selected comparison over MCP stdio."""

import argparse
import asyncio
import logging
from pathlib import Path

from .summary import ComparisonSummary, pin_comparison


async def serve(catalog: Path, alias: str) -> None:
    try:
        from mcp import stdio_server, types
        from mcp.server import Server
    except ModuleNotFoundError:
        raise SystemExit("Install the kinelab[mcp] extra to use the stdio server.") from None

    summary = pin_comparison(catalog, alias)
    tool = types.Tool(
        name="comparison_summary",
        description=(
            "Check coverage for the comparison selected by the host. "
            "Reconnect after an initial refusal or changes to the catalog or access."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema=ComparisonSummary.model_json_schema(mode="serialization"),
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )

    async def list_tools(context, params):
        return types.ListToolsResult(tools=[tool])

    async def call_tool(context, params):
        if params.name != tool.name or params.arguments:
            return types.CallToolResult(
                is_error=True,
                content=[types.TextContent(text="Call comparison_summary without arguments.")],
            )
        result = summary()
        return types.CallToolResult(
            content=[types.TextContent(text=result.model_dump_json(exclude_none=True))],
            structured_content=result.model_dump(mode="json", exclude_none=True),
        )

    server = Server("kinelab", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m kinelab.mcp", allow_abbrev=False)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--alias", required=True)
    args = parser.parse_args()
    # SDK diagnostics can include untrusted request values.
    logging.disable(logging.CRITICAL)
    asyncio.run(serve(args.catalog, args.alias))
