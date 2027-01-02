import asyncio
import runpy
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from kinelab.context import ReviewConnection
from kinelab.review_queue import review_incident

EXAMPLES = Path(__file__).parents[1] / "examples"
SCRIPT = EXAMPLES / "inspect_neighbors.py"


def _review(*, gap=False):
    launch = EXAMPLES / "verified-run" / "runs.toml"
    source = runpy.run_path(str(SCRIPT))["demo"](launch, gap=gap)
    connection = ReviewConnection(launch)
    turn = connection.get_review()["turn_ref"]
    incident = review_incident(connection, source.incidents, turn_ref=turn, direction="first")
    return connection, source, {"turn_ref": turn, "event_ref": incident["event_ref"]}


@pytest.fixture
def review():
    return _review()


def test_chat_and_sheet_keep_source_times_and_lateral_offset(review):
    from kinelab.inspection_pack import contact_sheet, inspect_neighbors

    connection, source, args = review
    result = inspect_neighbors(connection, source, **args)
    assert result["unit"] == "m"
    _, event, after = result["frames"]
    assert [f["seconds"] for f in result["frames"]] == ["7/6", "4/3", "3/2"]
    assert [f["candidate"]["object"] for f in result["frames"]] == [
        [3.0, 1.0, 0.0],
        [4.0, 1.0, 0.0],
        [5.0, 1.0, 0.0],
    ]
    assert event["baseline"]["object"] == [3.0, 1.0, 0.0]
    assert event["source_tick"] == 8
    assert event["candidate"]["layers"] == {"front": 1, "back": 2}
    assert after["candidate"]["layers"]["back"] is None
    assert event["estimate"] is None and event["uncertainty"] is None
    sheet = contact_sheet(connection, source, **args)
    assert "4/3 s" in sheet and "back gap" in sheet and "4.0, 1.0, 0.0" in sheet
    assert sheet.count('viewBox="0 0 8 4"') == 6
    for sample in (7, 8, 9):
        assert f"<summary>Check estimate at sample {sample}</summary>" in sheet
    detail = sheet.split("Check estimate at sample 8")[1].split("</details>")[0]
    assert "Estimate unknown" in detail and "Planned frames" in detail


def test_review_after_access_change_is_empty(review):
    from kinelab.inspection_pack import inspect_neighbors

    connection, source, args = review
    denied = replace(source, incidents=replace(source.incidents, can_inspect=lambda _: False))
    assert inspect_neighbors(connection, denied, **args)["status"] == "denied"
    changed = replace(source, digest="0" * 64)
    stale = inspect_neighbors(connection, changed, **args)
    assert stale["status"] == "stale" and set(stale) == {"status", "next_step"}


def test_temporary_chat_reuses_event_then_loses_access(tmp_path):
    mcp = pytest.importorskip("mcp")
    root = shutil.copytree(EXAMPLES / "verified-run", tmp_path / "verified-run")
    script = shutil.copy(SCRIPT, tmp_path)
    server = mcp.StdioServerParameters(command=sys.executable, args=[script, "--serve"])

    async def chat():
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            assert "inspect_neighbors" in [t.name for t in (await client.list_tools()).tools]
            turn = (await client.call_tool("get_review")).structured_content["turn_ref"]
            event = await client.call_tool(
                "review_incident", {"turn_ref": turn, "direction": "first"}
            )
            args = {"turn_ref": turn, "event_ref": event.structured_content["event_ref"]}
            result = await client.call_tool("inspect_neighbors", args)
            assert result.structured_content["frames"][1]["candidate"]["object"] == [4, 1, 0]
            assert str(root) not in result.model_dump_json()
            (root / "motion.csv").write_text("changed")
            stale = await client.call_tool("inspect_neighbors", args)
            assert stale.is_error and stale.structured_content["status"] == "stale"
            (root / "runs.toml").unlink()
            denied = await client.call_tool("inspect_neighbors", args)
            assert denied.is_error and set(denied.structured_content) == {"status", "next_step"}
            assert denied.structured_content["status"] == "denied"

    asyncio.run(chat())


def test_missing_displayed_frame_cannot_be_inferred_from_clocks(tmp_path):
    import subprocess

    from kinelab.inspection_pack import inspect_neighbors

    connection, source, args = _review(gap=True)
    result = inspect_neighbors(connection, source, **args)
    after = result["frames"][2]
    assert after["sample"] == 9
    assert after["source_tick"] is after["seconds"] is after["candidate"] is None

    path = tmp_path / "sheet.html"
    command = [sys.executable, SCRIPT, "--sheet", path]
    subprocess.run([*command, "--gap"], check=True, timeout=15)
    original = path.read_text()
    assert "sample 9" in original and "Source gap" in original
    refused = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15)
    assert refused.returncode and str(path) not in refused.stderr
    assert path.read_text() == original


def test_revocation_while_loading_discards_measurements(review):
    from kinelab.inspection_pack import inspect_neighbors

    connection, source, args = review
    allowed = True

    def load(window):
        nonlocal allowed
        allowed = False
        return source.load(window)

    restricted = replace(
        source, incidents=replace(source.incidents, can_inspect=lambda _: allowed), load=load
    )
    result = inspect_neighbors(connection, restricted, **args)
    assert result["status"] == "denied" and set(result) == {"status", "next_step"}


def test_shared_camera_does_not_hide_the_offset(review):
    import re

    from kinelab.inspection_pack import contact_sheet

    connection, source, args = review
    html = contact_sheet(connection, source, **args)
    assert re.findall(r'<circle cx="([^"]+)"', html.split("</h1>")[-1]) == [
        "2.0",
        "3.0",
        "3.0",
        "4.0",
        "4.0",
        "5.0",
    ]
    assert len(set(re.findall(r'<g transform="([^"]+)"', html))) == 1


def test_host_estimate_is_separate_from_source_and_unknown_at_contact(review):
    from kinelab.inspection_pack import contact_sheet, inspect_neighbors

    connection, source, args = review
    frames = inspect_neighbors(connection, source, **args)["frames"]
    assert frames[0]["estimate"] == [3.25, 1.0, 0.0]
    assert frames[0]["uncertainty"] == 0.25
    assert frames[2]["estimate"] == [4.75, 1.0, 0.0]
    html = contact_sheet(connection, source, **args)
    assert "3.25, 1.0, 0.0" in html and "0.25 m" in html and "Estimate unknown" in html


def test_clock_offset_is_not_silently_applied_to_observations(review):
    from kinelab.inspection_pack import inspect_neighbors

    connection, source, args = review
    pack = source.load(source.incidents.window)
    front, back = pack.clocks
    changed = pack.model_copy(update={"clocks": (front.model_copy(update={"offset": 1}), back)})
    source = replace(source, load=lambda _: changed, digest=changed.digest())
    row = inspect_neighbors(connection, source, **args)["frames"][1]
    assert row["planned"] == {"front": 0, "back": 2}
    assert row["candidate"]["layers"]["front"] == 1


def test_candidate_gap_keeps_measured_baseline_and_hides_estimate(review):
    from kinelab.inspection_pack import contact_sheet, inspect_neighbors

    connection, source, args = _review(gap=True)
    complete = review[1].load(source.incidents.window)
    gap = source.load(source.incidents.window)
    pack = complete.model_copy(update={"candidate": gap.candidate})
    source = replace(source, digest=pack.digest(), load=lambda _: pack)
    after = inspect_neighbors(connection, source, **args)["frames"][2]
    assert after["source_tick"] == 9 and after["seconds"] == "3/2"
    assert after["candidate"] is after["estimate"] is after["uncertainty"] is None
    assert after["baseline"]["object"] == [4, 1, 0]
    assert after["baseline"]["layers"] == {"front": 1, "back": 3}
    sheet = contact_sheet(connection, source, **args)
    assert "back 3" in sheet and sheet.count("Source gap") == 1


@pytest.mark.parametrize("tick", [9, 10])
def test_baseline_gap_requires_matching_display_time(review, tick):
    from fractions import Fraction

    from kinelab.inspection_pack import inspect_neighbors

    connection, source, args = review
    pack = source.load(source.incidents.window)
    recording = pack.baseline.recording
    first, event, after = recording.events.samples
    gap = after.model_copy(update={"source_tick": None, "seconds": Fraction(tick, 6)})
    events = recording.events.model_copy(update={"samples": (first, event, gap)})
    baseline = pack.baseline.model_copy(
        update={"recording": replace(recording, events=events, poses=recording.poses[:2])}
    )
    changed = pack.model_copy(update={"baseline": baseline})
    source = replace(source, digest=changed.digest(), load=lambda _: changed)
    result = inspect_neighbors(connection, source, **args)
    if tick == 10:
        assert result["status"] == "stale"
    else:
        after = result["frames"][2]
        assert after["baseline"] is None
        assert after["candidate"]["object"] == [5, 1, 0]
        assert after["estimate"] == [4.75, 1, 0]
