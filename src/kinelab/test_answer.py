import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path

import pytest

UNAVAILABLE = {
    "status": "unavailable",
    "next_step": "Check the selected review and its evidence before asking again.",
}
SCRIPT = str(Path("examples/investigate.py").resolve())
sdk = pytest.mark.anyio if find_spec("mcp") else pytest.mark.skip(reason="Needs the MCP extra")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@sdk
async def test_first_tools_only_answer_matches_offline_and_granular_calls(tmp_path):
    import mcp

    server = mcp.StdioServerParameters(
        command=sys.executable, args=[SCRIPT, "--serve"], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert "answer_review" in tools
        assert tools["answer_review"].input_schema["properties"] == {}
        assert tools["answer_review"].annotations.read_only_hint

        async def ask(name, **args):
            result = await client.call_tool(name, args)
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content
            return result.structured_content

        answer = await ask("answer_review")
        turn = answer.pop("turn_ref")
        offline = await asyncio.to_thread(
            subprocess.check_output, [sys.executable, SCRIPT, "--answer"], cwd=tmp_path
        )
        assert answer == json.loads(offline)
        follow = answer["follow_up"]
        assert follow["tool"] == "inspect_neighbors"
        nearby = await ask(follow["tool"], turn_ref=turn, event_ref=follow["event_ref"])
        assert [f["sample"] for f in nearby["frames"]] == [7, 8, 9]
        review = await ask("get_review")
        assert turn == review["turn_ref"] and answer["question"] == review["question"]
        args = {"turn_ref": turn, "check_id": "arrival"}
        row = (await ask("inspect_check", **args))["row"]
        assert answer["measurement"] == row
        assert row["change"] == "worsened"
        assert (
            row["baseline"],
            row["candidate"],
            row["delta"],
            row["unit"],
            row["preferred"],
        ) == (180, 120, -60, "s", "higher")
        support = await ask("inspect_support", **args)
        assert answer["paired_windows"] == support["paired_windows"] == 3
        assert answer["independent_recordings"] == support["independent_recordings"] == 2
        citation = await ask("cite_moment", turn_ref=turn)
        assert follow["event_ref"] == citation["event_ref"]
        assert answer["source"] == citation["window"]
        assert answer["frame"] == citation["original"]["sample"] == 8
        assert answer["seconds"] == citation["original"]["seconds"] == "4/3"
        assert answer["incomplete"] == citation["incomplete"]
        assert answer["incomplete"]["candidate"] is None
        assert citation["limitation"] in answer["limitations"]
        assert support["limitation"] in answer["limitations"]
        assert (await client.call_tool("answer_review", {"accept": True})).is_error
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("change", ["input", "project", "support", "access", "turn", "source"])
def test_recheck_after_citation_withholds_all_facts(tmp_path, monkeypatch, change):

    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    allowed = True
    support = replace(
        binding.support,
        authorize=lambda: binding.support.grouping if allowed or change != "support" else None,
    )
    connection = ReviewConnection(launch, measurements=replace(binding, support=support))
    incidents = replace(
        pending.inspection.incidents, can_inspect=lambda _: allowed or change != "access"
    )
    pending.inspection = replace(pending.inspection, incidents=incidents)
    cite = pending.cite

    def interrupt(*args):
        nonlocal allowed
        offer = cite(*args)
        if allowed:
            assert offer["status"] == "ready"
            allowed = False
            if change == "input":
                (launch.parent / "stop-02-export").write_bytes(b"changed")
            elif change == "project":
                launch.write_text(launch.read_text().replace("movement", "other"))
            elif change == "turn":
                connection._turn = "another"
            elif change == "source":
                pending.inspection = replace(pending.inspection, load=lambda _: None)
        return offer

    monkeypatch.setattr(pending, "cite", interrupt)
    assert answer_review(connection, pending) == UNAVAILABLE
    assert not allowed and pending.selection == 9


@pytest.mark.parametrize("flag", ["--stale", "--missing"])
def test_offline_missing_inputs_withhold_evidence(tmp_path, flag):
    result = subprocess.run(
        [sys.executable, SCRIPT, "--answer", flag],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1 and json.loads(result.stdout) == UNAVAILABLE
    assert not list(tmp_path.iterdir())


def test_missing_group_withholds_answer_without_loading_neighbors(tmp_path, monkeypatch):

    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    grant = binding.support.grouping
    partial = grant.model_copy(update={"approved": grant.approved[:-1]})
    support = replace(binding.support, grouping=partial, authorize=lambda: partial)
    connection = ReviewConnection(launch, measurements=replace(binding, support=support))
    pending.inspection = replace(
        pending.inspection, load=lambda _: pytest.fail("read without support")
    )
    assert answer_review(connection, pending) == UNAVAILABLE


@pytest.mark.parametrize(
    ("trigger", "revoked"),
    [("full", "grouping"), ("full", "short"), ("grouping", "full"), ("short", "full")],
)
def test_final_grant_cannot_revoke_other_evidence(tmp_path, monkeypatch, trigger, revoked):
    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    active = {"grouping": True, "short": True, "full": True}
    citations = 0
    cite = pending.cite

    def completed(*args):
        nonlocal citations
        offer = cite(*args)
        citations += 1
        return offer

    def allowed(which):
        if citations == 2 and which == trigger:
            active[revoked] = False
        return active[which]

    def grant(source, which):
        return replace(
            source, incidents=replace(source.incidents, can_inspect=lambda _: allowed(which))
        )

    monkeypatch.setattr(pending, "cite", completed)
    pending.grant_revision = lambda: int(not all(active.values()))
    pending.inspection = grant(pending.inspection, "full")
    pending.incomplete = grant(pending.incomplete, "short")
    support = replace(
        binding.support,
        authorize=lambda: binding.support.grouping if allowed("grouping") else None,
    )
    connection = ReviewConnection(launch, measurements=replace(binding, support=support))
    result = answer_review(connection, pending)
    assert not active[revoked]
    assert result == UNAVAILABLE


@pytest.mark.parametrize("revision", [None, False, -1, "new", 2])
def test_invalid_or_changed_revision_withholds_answer(tmp_path, monkeypatch, revision):
    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection
    from kinelab.review_return import Investigation

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    legacy = Investigation(pending.inspection, pending.incomplete, pending.selection)
    assert answer_review(connection, legacy) == UNAVAILABLE
    values = iter([0, revision])
    pending.grant_revision = lambda: next(values)
    assert answer_review(connection, pending) == UNAVAILABLE


@sdk
@pytest.mark.parametrize("legacy", [False, True])
async def test_only_bound_investigation_offers_answer(tmp_path, monkeypatch, legacy):
    from contextlib import nullcontext
    from functools import partial

    import mcp
    from anyio import create_task_group
    from mcp.shared.memory import create_client_server_memory_streams

    from kinelab.context import ReviewConnection
    from kinelab.review_mcp import _serve
    from kinelab.review_return import Investigation

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    if legacy:
        pending = Investigation(pending.inspection, pending.incomplete, pending.selection)
    async with (
        create_client_server_memory_streams() as (client, server),
        create_task_group() as tasks,
    ):
        monkeypatch.setattr(mcp, "stdio_server", lambda: nullcontext(server))
        tasks.start_soon(partial(_serve, connection, pending=pending))
        async with mcp.ClientSession(*client) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert "cite_moment" in names
            assert ("answer_review" in names) is not legacy
            pending.inspection = replace(pending.inspection)
            assert "answer_review" not in {t.name for t in (await session.list_tools()).tools}
            assert (await session.call_tool("answer_review", {})).is_error
            assert not (await session.call_tool("get_review", {})).is_error
        tasks.cancel_scope.cancel()
