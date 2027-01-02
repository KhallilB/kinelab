import json
import sys
from contextlib import asynccontextmanager
from runpy import run_path

import pytest

from kinelab.decision_view import decision_view

mcp = pytest.importorskip("mcp")
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def connect(*args):
    server = mcp.StdioServerParameters(command=sys.executable, args=list(args))
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        review = (await client.call_tool("get_review")).structured_content
        yield client, review


@pytest.mark.parametrize(
    ("case", "revision"), [("complete", "timing-v1"), ("missing", "timing-v1-missing")]
)
async def test_follow_both_decreases_to_verified_measurements(case, revision):
    sample = run_path("examples/decision.py")["sample"]
    view = decision_view(**sample(missing=case == "missing"))
    async with connect("examples/review_measurements.py", case) as (client, review):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        schema = tools["inspect_check"].input_schema
        assert set(schema["properties"]["check_id"]["enum"]) == {"coverage", "delay", "arrival"}
        assert review["evidence_revision"] == revision
        assert review["measurements"] == ["delay", "arrival"]
        for expected in view.rows[:2]:
            args = {"turn_ref": review["turn_ref"], "check_id": expected.metric_id}
            result = await client.call_tool("inspect_check", args)
            assert result.is_error == (case == "missing")
            data = result.structured_content
            assert data == json.loads(result.content[0].text)
            assert data == {
                "schema": "review-measurement-v1",
                "status": "blocked" if case == "missing" else "ready",
                **args,
                "sample": 8,
                "unit": "frame",
                "evidence_revision": revision,
                "scored_offset_seconds": "0",
                "row": expected.model_dump(exclude={"label"}),
                "code": view.code,
                "next_step": view.next_step,
                "limitation": view.limitations,
            }
        for check in ("departure", "hidden"):
            denied = await client.call_tool(
                "inspect_check", {"turn_ref": review["turn_ref"], "check_id": check}
            )
            assert denied.is_error and check not in denied.model_dump_json()
            assert denied.structured_content["code"] == "check_unavailable"


async def test_measurement_revalidates_both_exports_and_launch(tmp_path):
    root = tmp_path / "example"
    command = """
import asyncio, sys
from pathlib import Path
sys.path.insert(0, "examples")
from review_measurements import run
asyncio.run(run(Path(sys.argv[1]), False))
"""
    async with connect("-c", command, str(root)) as (client, review):
        args = {"turn_ref": review["turn_ref"], "check_id": "delay"}
        assert not (await client.call_tool("inspect_check", args)).is_error
        for name, code in [
            ("stop-01-export", "artifact_changed"),
            ("stop-02-export", "artifact_changed"),
            ("comparisons.toml", "catalog_changed"),
            ("launch.toml", "check_unavailable"),
        ]:
            path = root / name
            original = path.read_bytes()
            path.write_bytes(
                original.replace(b"sample = 8", b"sample = 9")
                if name == "launch.toml"
                else original + b" "
            )
            error = await client.call_tool("inspect_check", args)
            assert error.is_error and error.structured_content["code"] == code
            assert error.structured_content["next_step"]
            assert "row" not in error.structured_content and name not in error.model_dump_json()
            path.write_bytes(original)


@pytest.mark.parametrize("change", ["window", "revision", "offset", "candidate_offset"])
def test_wrong_source_or_scored_coordinate_cannot_back_a_number(tmp_path, monkeypatch, change):
    from dataclasses import replace
    from fractions import Fraction
    from shutil import copytree

    from kinelab.context import MeasurementReview, ReviewConnection

    monkeypatch.syspath_prepend("examples")
    host = run_path("examples/review_measurements.py")
    root = copytree(host["ROOT"], tmp_path / "example")
    inputs = host["_sample"](root, False, "movement", "Delay")
    launch = root / "launch.toml"
    launch.write_text(host["LAUNCH"].format(revision="timing-v1"))
    binding = MeasurementReview(launch.read_bytes(), "stop", Fraction(0), inputs)
    if change == "window":
        binding = replace(binding, window_id="other")
    elif change == "revision":
        launch.write_text(host["LAUNCH"].format(revision="timing-v2"))
    elif change == "offset":
        binding = replace(binding, offset_seconds=Fraction(1))
    else:
        preview = inputs["preview"]
        inputs["preview"] = replace(
            preview, candidate=replace(preview.candidate, seconds=(Fraction(1),))
        )
    connection = ReviewConnection(launch, measurements=binding)
    answer = connection.inspect_check(
        turn_ref=connection.get_review()["turn_ref"], check_id="delay"
    )
    assert answer["code"] == "check_unavailable"
    assert "row" not in answer and answer["next_step"]
