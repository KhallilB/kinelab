"""Print the synthetic reach viewer or serve it over MCP."""

import argparse
import asyncio
import json
import re
import sys
from hashlib import sha256
from pathlib import Path

from reach import stimulus

VIEWER = Path(__file__).resolve().parents[1] / "studio" / "reach"


def render(clips):
    try:
        template = (VIEWER / "index.html").read_text(encoding="utf-8")
        script = (VIEWER / "dist/viewer.js").read_text(encoding="utf-8")
    except OSError:
        raise SystemExit("Viewer unavailable. Build the reach viewer and try again.") from None
    script = re.sub(r"</(?=script)", r"<\\/", script, flags=re.IGNORECASE)
    data = json.dumps(clips, separators=(",", ":"))
    return template.replace("DATAHERE", data).replace("JSHERE", script)


def first_hip_move(frames):
    return next(i for i, pose in enumerate(frames) if pose[0] != frames[0][0])


async def serve(page, clips):
    from mcp import MCPError, stdio_server, types
    from mcp.server import Server
    from mcp.server.apps import APP_MIME_TYPE

    uri = f"ui://reach/{sha256(page.encode()).hexdigest()}.html"
    resource = types.Resource(name="Synthetic reaches", uri=uri, mime_type=APP_MIME_TYPE)
    tool = types.Tool(
        name="view_reach",
        description="Compare two synthetic reaches. Request details to reveal the timing.",
        input_schema={
            "type": "object",
            "properties": {"details": {"type": "boolean"}},
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
        meta={"ui": {"resourceUri": uri}},
    )

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[tool])

    async def call_tool(ctx, params):
        args = params.arguments or {}
        details = args.get("details", False)
        if params.name != tool.name or args.keys() - {"details"} or type(details) is not bool:
            error = types.TextContent(text="Use view_reach with an optional details boolean.")
            return types.CallToolResult(is_error=True, content=[error])
        fps = clips["fps"]
        frames = len(clips["left"])
        result = {"selection": "synthetic-reach", "fps": fps, "frames": frames}
        text = f"Compare two synthetic reaches over {frames} frames at {fps} fps."
        if details:
            offset = first_hip_move(clips["right"]) - first_hip_move(clips["left"])
            delay = round(offset * 1000 / fps)
            result["start_delay_ms"] = delay
            text += f" The hips in B start moving {delay} ms after A."
        return types.CallToolResult(
            content=[types.TextContent(text=text)], structured_content=result
        )

    async def list_resources(ctx, params):
        return types.ListResourcesResult(resources=[resource])

    async def read_resource(ctx, params):
        if params.uri != uri:
            raise MCPError(types.INVALID_PARAMS, "Unknown viewer.")
        item = types.TextResourceContents(uri=uri, mime_type=APP_MIME_TYPE, text=page)
        return types.ReadResourceResult(contents=[item])

    server = Server(
        "kinelab-reach",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_read_resource=read_resource,
    )
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--serve", action="store_true")
    options = parser.parse_args()
    clips = stimulus(0, "right")
    page = render(clips)
    if options.serve:
        asyncio.run(serve(page, clips))
    else:
        sys.stdout.buffer.write(page.encode())
