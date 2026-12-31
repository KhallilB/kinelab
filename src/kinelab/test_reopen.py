import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kinelab.context import ReviewConnection


@pytest.fixture
def launch(tmp_path):
    root = Path(__file__).parents[2] / "examples" / "verified-run"
    return shutil.copytree(root, tmp_path / "sample") / "runs.toml"


def terminal(path, *args, code=0):
    result = subprocess.run(
        [sys.executable, "-m", "kinelab.reopen", "--launch", path, *args, "--json"],
        cwd=path.parent.parent,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == code, result.stderr
    assert not result.stderr and str(path.parent) not in result.stdout
    return json.loads(result.stdout)


def newer_sibling(path):
    first, evidence = path.read_text().split("[[reviews.evidence]]")
    path.write_text(
        first.replace('latest = "partial"', 'latest = "stop"')
        + "[[reviews.evidence]]"
        + evidence
        + "[[reviews.evidence]]"
        + evidence.replace('"partial"', '"stop"').replace("incomplete", "complete")
    )


def evidence_files(path):
    return {
        f.name: (f.stat().st_mtime_ns, f.read_bytes())
        for f in path.parent.iterdir()
        if f != path
    }


def test_terminal_reopens_the_original_pair_after_another_run(launch):
    files = evidence_files(launch)
    original = terminal(launch, "--save")
    assert original["summary"]["code"] == "coverage_blocked"
    assert original["reference"] in original["reopen"]
    newer_sibling(launch)
    assert ReviewConnection(launch).get_review()["evidence_revision"] == "stop"
    restored = terminal(launch, "--resume", original["reference"])
    assert restored == original
    assert evidence_files(launch) == files


def test_changed_and_revoked_do_not_update_saved_receipts(launch):
    reference = terminal(launch, "--save")["reference"]
    launch.with_name("motion.csv").write_text("private changed source")
    files = evidence_files(launch)
    stale = terminal(launch, "--resume", reference, code=1)
    assert stale["status"] == "stale"
    launch.write_text(
        launch.read_text().replace('permitted_reviews = ["stop"]', "permitted_reviews = []")
    )
    denied = terminal(launch, "--resume", reference, code=2)
    assert denied["status"] == "denied"
    for result in (stale, denied):
        assert not {"runs", "summary", "turn_ref"} & result.keys()
        assert result["next_step"]
    assert evidence_files(launch) == files


def test_replacing_catalog_pair_cannot_move_reference(launch):
    ref = terminal(launch, "--save")["reference"]
    catalog = launch.with_name("comparisons.toml")
    catalog.write_text(
        catalog.read_text()
        .replace("comparisons.stop", "comparisons.swap")
        .replace("comparisons.partial", "comparisons.stop")
        .replace("comparisons.swap", "comparisons.partial")
    )
    assert terminal(launch, "--resume", ref, code=1)["status"] == "stale"


def test_fresh_chats_share_the_terminal_result_and_recheck_access(launch):
    mcp = pytest.importorskip("mcp")
    original = terminal(launch, "--save")
    newer_sibling(launch)
    server = mcp.StdioServerParameters(
        command=sys.executable,
        cwd=str(launch.parent.parent),
        args=[
            "-m",
            "kinelab.reopen",
            "--launch",
            str(launch),
            "--resume",
            original["reference"],
            "--serve",
        ],
    )

    async def chat(revoke):
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            review = (await client.call_tool("get_review")).structured_content
            assert review["evidence_revision"] == "partial"
            turn = review["turn_ref"]
            args = {"turn_ref": turn, "check_id": "coverage"}
            restored = (await client.call_tool("inspect_check", args)).structured_content
            assert restored["runs"] == original["runs"]
            assert restored["summary"] == original["summary"]
            if revoke:
                launch.with_name("motion.csv").write_text("changed")
                stale = await client.call_tool("inspect_check", args)
                assert stale.is_error and stale.structured_content["status"] == "stale"
                launch.unlink()
                denied = await client.call_tool("inspect_check", args)
                assert denied.is_error and denied.structured_content["status"] == "unavailable"
            return turn

    assert asyncio.run(chat(False)) != asyncio.run(chat(True))


def test_denied_selection_never_exposes_a_sibling(launch):
    from kinelab.reopen import _Comparison

    other = launch.with_name("inspect.toml")
    other.write_text(other.read_text().replace('["stop", "turn"]', '["turn"]'))
    connection = _Comparison(other, "unknown")
    assert connection.overview()["status"] == "denied"


def test_wrong_receipt_pair_cannot_open_a_turn(launch):
    from kinelab.reopen import _Comparison

    ref = terminal(launch, "--save")["reference"]
    connection = _Comparison(launch, ref[:64] + "0" * 64)
    assert connection.get_review()["status"] == "stale"
    assert "turn_ref" not in connection.get_review()


def test_fresh_chat_reports_stale_only_while_authorized(launch):
    mcp = pytest.importorskip("mcp")
    launch = launch.with_name("inspect.toml")
    ref = terminal(launch, "--save")["reference"]
    launch.with_name("motion.csv").write_text("changed")
    stale = terminal(launch, "--resume", ref, code=1)
    assert stale["code"] == "artifact_changed"
    server = mcp.StdioServerParameters(
        command=sys.executable,
        args=["-m", "kinelab.reopen", "--launch", str(launch), "--resume", ref, "--serve"],
    )

    async def refusal(client, expected):
        for name in ("get_review", "overview"):
            answer = await client.call_tool(name)
            assert answer.is_error and answer.structured_content == expected
            assert set(expected) == {"schema", "status", "code", "next_step"}
        assert [tool.name for tool in (await client.list_tools()).tools] == ["get_review"]
        assert not (await client.list_resources()).resources
        assert not (await client.list_prompts()).prompts

    async def chat(revoke):
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            if revoke:
                await refusal(client, stale)
                launch.write_text(launch.read_text().replace('["stop", "turn"]', '["turn"]'))
            denied = terminal(launch, "--resume", ref, code=2)
            assert denied["status"] == "denied"
            await refusal(client, denied)

    asyncio.run(chat(True))
    asyncio.run(chat(False))
