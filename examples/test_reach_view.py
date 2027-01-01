"""Check the offline page against two disposable MCP sessions."""

import asyncio
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import mcp
from reach import stimulus

HOST = Path(__file__).with_name("reach_view.py")


async def check_client(page):
    server = mcp.StdioServerParameters(command=sys.executable, args=[str(HOST), "--serve"])
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        (tool,) = (await client.list_tools()).tools
        assert tool.name == "view_reach" and tool.annotations.read_only_hint
        uri = tool.meta["ui"]["resourceUri"]
        assert uri == f"ui://reach/{sha256(page).hexdigest()}.html"
        (resource,) = (await client.list_resources()).resources
        assert str(resource.uri) == uri
        (item,) = (await client.read_resource(uri)).contents
        assert item.mime_type == "text/html;profile=mcp-app" and item.text.encode() == page

        preview = await client.call_tool(tool.name)
        assert preview.structured_content == {
            "selection": "synthetic-reach",
            "fps": 30,
            "frames": 60,
        }
        assert "200 ms" not in preview.content[0].text
        details = await client.call_tool(tool.name, {"details": True})
        assert details.structured_content == {
            **preview.structured_content,
            "start_delay_ms": 200,
        }
        assert "200 ms" in details.content[0].text
        for args in ({"path": "other"}, {"details": "true"}):
            assert (await client.call_tool(tool.name, args)).is_error
        try:
            await client.read_resource("ui://reach/other.html")
        except mcp.MCPError:
            pass
        else:
            raise AssertionError("Unexpected resource available")


def main():
    page = subprocess.check_output([sys.executable, "-S", HOST])
    assert json.dumps(stimulus(0, "right"), separators=(",", ":")).encode() in page
    assert b"JSHERE" not in page
    for _ in range(2):
        asyncio.run(check_client(page))


if __name__ == "__main__":
    main()
