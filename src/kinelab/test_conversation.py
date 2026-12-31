import json
import sys
from contextlib import asynccontextmanager

import pytest

mcp = pytest.importorskip("mcp")
pytestmark = pytest.mark.anyio

OTHER_PROJECT = """
import asyncio, sys
from fractions import Fraction
from pathlib import Path
from shutil import copytree

sys.path.insert(0, "examples")
from decision import ROOT, _sample
from review_measurements import LAUNCH
from kinelab.context import MeasurementReview
from kinelab.review_mcp import serve

root = copytree(ROOT, Path(sys.argv[1]))
inputs = _sample(root, False, "other", "Delay")
approved = LAUNCH.replace('"movement"', '"other"').format(revision="timing-v1").encode()
launch = root / "launch.toml"
launch.write_bytes(approved)
binding = MeasurementReview(approved, "stop", Fraction(0), inputs)
asyncio.run(serve(launch, measurements=binding))
"""


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def tools_only(*args):
    server = mcp.StdioServerParameters(command=sys.executable, args=list(args))
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert {"get_review", "inspect_check", "prepare_reply"} <= tools
        review = (await client.call_tool("get_review")).structured_content
        yield client.call_tool, review


async def investigate(call, review):
    checks = {}
    for name in review["measurements"]:
        args = {"turn_ref": review["turn_ref"], "check_id": name}
        result = await call("inspect_check", args)
        check = result.structured_content
        assert result.is_error == (check["status"] == "blocked")
        for key in ("turn_ref", "unit", "sample", "evidence_revision"):
            assert check[key] == review[key]
        checks[name] = check
    question = {
        "turn_ref": review["turn_ref"],
        "check_id": "arrival",
        "advice": "What is still unknown, and what should I check next?",
    }
    reply = (await call("prepare_reply", question)).structured_content
    assert reply["facts"] == checks["arrival"]
    assert reply["cause"] == "unknown" and reply["limitation"]
    return checks, reply["next_step"]


async def test_fresh_conversation_stops_at_a_project_switch_or_changed_export(tmp_path):
    async with tools_only("examples/review_measurements.py") as (call, first):
        checks, step = await investigate(call, first)
        row = checks["arrival"]["row"]
        assert (row["baseline"], row["candidate"], row["delta"], row["unit"]) == (
            3,
            2,
            -1,
            "min",
        )
        assert (first["sample"], first["unit"], first["evidence_revision"]) == (
            8,
            "frame",
            "timing-v1",
        )
        assert "original recording" in step

    root = tmp_path / "other"
    async with tools_only("-c", OTHER_PROJECT, str(root)) as (call, current):
        assert first["project"] != current["project"]
        assert first["selection"] == current["selection"]
        assert first["evidence_revision"] == current["evidence_revision"]
        args = {"check_id": "arrival", "advice": "What should I check next?"}
        before = {p: p.read_bytes() for p in root.iterdir()}
        old = await call("prepare_reply", args | {"turn_ref": first["turn_ref"]})
        assert_refused(old, "check_unavailable")
        await investigate(call, current)
        export = root / "stop-02-export"
        changed = before[export].replace(b"120", b"121", 1)
        assert changed != before[export]
        export.write_bytes(changed)
        stale = await call("prepare_reply", args | {"turn_ref": current["turn_ref"]})
        assert_refused(stale, "artifact_changed")
        assert {p: p.read_bytes() for p in root.iterdir()} == before | {export: changed}


def assert_refused(result, code):
    data = result.structured_content
    assert result.is_error and data == json.loads(result.content[0].text)
    assert data.keys() <= {"schema", "status", "code", "next_step"}
    assert data["code"] == code and data["next_step"]


async def test_incomplete_conversation_reports_what_to_restore():
    async with tools_only("examples/review_measurements.py", "missing") as (call, review):
        checks, step = await investigate(call, review)
        assert checks["delay"]["row"]["candidate"] == 0
        assert checks["arrival"]["row"]["candidate"] is None
        assert all(check["row"]["delta"] is None for check in checks.values())
        assert "missing measurements" in step
