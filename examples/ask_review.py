"""Use a single MCP session to verify the current question without a model."""

import argparse
import asyncio
import sys
from pathlib import Path

import mcp


async def ask(sample):
    folder = Path(__file__).resolve().parent
    if sample == "coverage":
        launch = folder / "verified-run" / "inspect.toml"
        args = ["-m", "kinelab.review_mcp", "--launch", str(launch)]
        checks = ["coverage"]
    else:
        case = "missing" if sample == "missing" else "complete"
        args = [str(folder / "review_measurements.py"), case]
        checks = ["delay", "arrival"]
    server = mcp.StdioServerParameters(command=sys.executable, args=args)
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        tools = {tool.name for tool in (await client.list_tools()).tools}
        if not {"get_review", "inspect_check"} <= tools:
            return None
        current = await client.call_tool("get_review")
        if current.is_error:
            return None
        review = current.structured_content
        results = []
        for name in checks:
            if name not in review["checks"]:
                return None
            args = {"turn_ref": review["turn_ref"], "check_id": name}
            reply = await client.call_tool("inspect_check", args)
            data = reply.structured_content
            expected = "review-check-v1" if name == "coverage" else "review-measurement-v1"
            if not data or data.get("schema") != expected or data.get("check_id") != name:
                return None
            if reply.is_error and data.get("code") != "missing_measurement":
                return None
            fields = ("turn_ref", "sample", "unit", "evidence_revision")
            if any(data.get(key) != review[key] for key in fields):
                return None
            results.append(data)
        follow_up = None
        if sample == "follow-up":
            if "prepare_reply" not in tools:
                return None
            claim = "The recording caused the change."
            reply = await client.call_tool(
                "prepare_reply",
                {"turn_ref": review["turn_ref"], "check_id": "arrival", "advice": claim},
            )
            follow_up = reply.structured_content
            if (
                reply.is_error
                or not follow_up
                or follow_up.get("schema") != "review-reply-v1"
                or follow_up.get("status") != "ready"
                or follow_up.get("turn_ref") != review["turn_ref"]
                or follow_up.get("check_id") != "arrival"
                or follow_up.get("facts") != results[-1]
                or follow_up.get("untrusted_advice") != claim
                or follow_up.get("cause") != "unknown"
            ):
                return None
        return review, results, follow_up


def show_coverage(check):
    summary = check["summary"]
    counts = summary["coverage"]
    print(f"Coverage {summary['status']} · planned intervals {counts['expected']}")
    for role in ("baseline", "candidate"):
        row = counts[role]
        print(f"{role.title()} missed {row['missing']} and had {row['unexpected']} extra.")
        if row["changed"]:
            print("Changed " + ", ".join(row["changed"]))
    print(check["limitation"])
    print(summary["next_step"])


def reading(number, unit):
    return "missing" if number is None else f"{number:g} {unit}"


def show_timings(checks):
    print(f"Time within the interval · scored offset {checks[0]['scored_offset_seconds']} s")
    for check in checks:
        row = check["row"]
        unit = row["unit"]

        print(
            f"{row['metric_id'].title()} · {row['window_id']} · "
            f"{reading(row['baseline'], unit)} to {reading(row['candidate'], unit)}"
        )
        if check["status"] == "blocked":
            print("Comparison blocked · no direction verified")
        else:
            print(f"{row['delta']:+g} {unit} · {row['preferred']} preferred · {row['change']}")
    print(checks[0]["limitation"])
    print(checks[0]["next_step"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "sample",
        choices=["coverage", "timing", "missing", "follow-up"],
        default="coverage",
        nargs="?",
    )
    sample = parser.parse_args().sample
    answer = asyncio.run(ask(sample))
    if answer is None:
        raise SystemExit("Check access and restore the approved sample before retrying.")
    review, checks, follow_up = answer
    print(review["question"])
    print(f"{review['unit']} {review['sample']} · revision {review['evidence_revision']}")
    if sample == "coverage":
        show_coverage(checks[0])
    else:
        show_timings(checks)

    if follow_up:
        print("Did the recording cause the change?")
        print("Cause unknown.", follow_up["limitation"])
        print(follow_up["next_step"])
        print("Unverified suggestion ·", follow_up["untrusted_advice"])
