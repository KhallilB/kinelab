import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.supply_report import supply_report

balance = run_path("src/kinelab/test_balance.py")
FOLLOW, TURN = balance["FOLLOW"], balance["TURN"]
plan, samples = balance["plan"], balance["samples"]


def test_repeated_and_unmatched_rows_cannot_fill_a_quota():
    first, *rest = samples(study=(1,))
    report = supply_report(
        plan(TURN, FOLLOW),
        [first, replace(first, label="copy"), *rest],
        unmatched=[replace(first, source_sha256="a" * 64)],
    )
    turn, follow = report.groups
    assert turn.study.model_dump() == {
        "requested": 2,
        "eligible": 2,
        "independent": 1,
        "repeated": 1,
        "unmatched": 1,
        "missing": 1,
    }
    assert (follow.study.missing, follow.control.missing) == (2, 2)
    assert "follow" in report.text()
    assert report.status == "blocked"


@pytest.mark.parametrize(
    "study,control,policy,issue",
    [
        ((0, 4), (1, 3), "block", "dispersion_gap"),
        ((2, 2), (2, 2), "block", "zero_dispersion"),
        ((2, 2), (2, 2), "exact", None),
    ],
)
def test_enough_rows_still_require_the_planned_variation(study, control, policy, issue):
    report = supply_report(
        plan(TURN, zero_reference=policy), samples(study=study, control=control)
    )
    assert report.zero_reference == policy
    assert report.groups[0].study.missing == 0
    if issue:
        assert report.status == "blocked"
        assert issue in report.groups[0].issues
        assert "variation" in report.next_step and issue in report.text()
    else:
        assert report.status == "review"
    assert report.launch_allowed is False


def command(*args):
    return subprocess.check_output(
        [sys.executable, "examples/study_supply.py", *args], text=True
    )


def test_overlapping_pools_show_both_shortages_before_technical_details():
    report = json.loads(command("--json"))
    text = command()
    group = report["groups"][0]
    assert (group["study"]["missing"], group["control"]["missing"]) == (6, 3)
    assert "shared_source" in group["issues"]
    assert report["status"] == "blocked" and not report["launch_allowed"]
    assert "study 2 of 8, missing 6" in text and "control 2 of 5, missing 3" in text
    assert text.index("missing 3") < text.index("shared_source")
    assert report["next_step"] in text
    assert "6" in report["next_step"] and "study" in report["next_step"]


def test_tools_only_owner_followup_revocation_and_rater_isolation(tmp_path):
    mcp = pytest.importorskip("mcp")
    grant = tmp_path / "grant"
    grant.touch()
    assignment = tmp_path / "assignment"
    assignment.write_bytes(b"unchanged")
    expected = json.loads(command("--json"))
    server_code = """
import asyncio,runpy,sys
from pathlib import Path
from kinelab.supply_report import serve
report=runpy.run_path("examples/study_supply.py")["sample"]()
asyncio.run(serve(report, Path(sys.argv[1]).exists))
"""

    async def check(owner):
        server = mcp.StdioServerParameters(
            command=sys.executable, args=["-c", server_code, str(grant)]
        )
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            init = await client.initialize()
            assert init.capabilities.resources is None and init.capabilities.prompts is None
            call = "study_supply"
            if owner:
                tools = (await client.list_tools()).tools
                assert [t.name for t in tools] == [call] and tools[0].annotations.read_only_hint
                result = await client.call_tool(call)
                assert result.content[0].text == command().strip()
                data = result.structured_content
                ref = data.pop("turn_ref")
                assert data == expected
                args = {"group": 1, "turn_ref": ref}
                detail = await client.call_tool(call, args)
                assert detail.structured_content["groups"] == expected["groups"][:1]
                assert detail.structured_content["next_step"] == expected["next_step"]
                for invalid in (
                    {"group": 1},
                    dict(args, path="private"),
                    dict(args, turn_ref="stale"),
                    dict(args, group=999),
                ):
                    assert (await client.call_tool(call, invalid)).is_error
                grant.unlink()
            else:
                args = {}
            assert not (await client.list_tools()).tools
            denied = await client.call_tool(call, args)
            assert denied.is_error and "control" not in denied.model_dump_json()
            if owner:
                grant.touch()
                assert (await client.call_tool(call, args)).is_error
                fresh = (await client.call_tool(call)).structured_content["turn_ref"]
                assert fresh != ref
                assert not (await client.call_tool(call, dict(args, turn_ref=fresh))).is_error
                grant.unlink()

    asyncio.run(check(True))
    asyncio.run(check(False))
    assert list(tmp_path.iterdir()) == [assignment] and assignment.read_bytes() == b"unchanged"


def test_blocked_zero_control_needs_new_controls_not_more_identical_rows():
    report = supply_report(plan(TURN), samples(study=(2, 2), control=(2, 2)))
    assert "nonzero variation" in report.next_step


def test_overlap_still_requires_replacements_even_when_counts_are_short():
    report = json.loads(command("--json"))
    assert "Replace shared recordings" in report["next_step"]


def test_unplanned_failed_matches_do_not_disappear_from_balanced_study():
    report = supply_report(plan(TURN), samples(), unmatched=samples(FOLLOW, start=10))
    assert report.unplanned == 4
    assert report.status == "blocked" and "unplanned" in report.next_step


@pytest.mark.parametrize("order", ["reverse", "duplicate"])
def test_followup_requires_one_matching_group_number(order):
    mcp = pytest.importorskip("mcp")
    code = """
import asyncio,runpy,sys
from kinelab.supply_report import serve
report=runpy.run_path("examples/study_supply.py")["sample"]()
first,second=report.groups
groups=(second,first) if sys.argv[1]=="reverse" else (first,first)
asyncio.run(serve(report.model_copy(update={"groups":groups}),lambda:True))
"""

    async def check():
        server = mcp.StdioServerParameters(command=sys.executable, args=["-c", code, order])
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            ref = (await client.call_tool("study_supply")).structured_content["turn_ref"]
            detail = await client.call_tool("study_supply", {"group": 1, "turn_ref": ref})
            if order == "duplicate":
                assert detail.is_error
            else:
                assert detail.structured_content["groups"][0]["group"] == 1

    asyncio.run(check())
