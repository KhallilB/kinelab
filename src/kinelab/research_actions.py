"""One analyst connection to a closed identification panel and a named source."""

import json

from .event_list import WindowRef
from .studies.actions import StudyGrant, StudyReview, StudySession, unavailable

__all__ = ["StudyGrant", "StudyReview", "StudySession", "serve", "unavailable"]


async def serve(review: StudyReview):
    from mcp import stdio_server, types
    from mcp.server import Server

    session = StudySession(review)
    tool = types.Tool(
        name="study_analysis",
        description="Read the planned closed panel result without arguments. If offered, pass its turn_ref and citation together for the exploratory interval only. No votes, individual answers, exports or writes.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "turn_ref": {"type": "string"},
                "citation": WindowRef.model_json_schema(),
            },
        },
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )

    async def list_tools(ctx, params):
        visible = StudySession(review).read({})["status"] == "ready"
        return types.ListToolsResult(tools=[tool] if visible else [])

    async def call_tool(ctx, params):
        result = (
            session.read(params.arguments or {}) if params.name == tool.name else unavailable()
        )
        return types.CallToolResult(
            is_error=result["status"] != "ready",
            content=[types.TextContent(text=json.dumps(result))],
            structured_content=result,
        )

    server = Server("kinelab", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())
