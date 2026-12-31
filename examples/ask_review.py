"""Use a single MCP session to verify the current question without a model."""

import asyncio
import sys
from pathlib import Path

import mcp


async def ask():
    launch = Path(__file__).resolve().parent / "verified-run" / "inspect.toml"
    server = mcp.StdioServerParameters(
        command=sys.executable, args=["-m", "kinelab.review_mcp", "--launch", str(launch)]
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        tools = {tool.name for tool in (await client.list_tools()).tools}
        if not {"get_review", "inspect_check"} <= tools:
            return None
        current = await client.call_tool("get_review")
        if current.is_error:
            return None
        review = current.structured_content
        args = {"turn_ref": review["turn_ref"], "check_id": "coverage"}
        reply = await client.call_tool("inspect_check", args)
        result = reply.structured_content
        if reply.is_error or not result:
            return None
        fields = ("turn_ref", "sample", "unit", "evidence_revision")
        if any(result[key] != review[key] for key in fields):
            return None
        return review["question"], result


if __name__ == "__main__":
    answer = asyncio.run(ask())
    if answer is None:
        raise SystemExit("Check access and restore the approved sample before retrying.")
    question, check = answer
    summary = check["summary"]
    counts = summary["coverage"]
    print(question)
    print(f"{check['unit']} {check['sample']} · revision {check['evidence_revision']}")
    print(f"Coverage {summary['status']} · planned intervals {counts['expected']}")
    for role in ("baseline", "candidate"):
        row = counts[role]
        print(f"{role.title()} missed {row['missing']} and had {row['unexpected']} extra.")
        if row["changed"]:
            print("Changed " + ", ".join(row["changed"]))
    print(check["limitation"])
    print(summary["next_step"])
