import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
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
        assert (
            answer["next_sample"]
            == citation["next_sample"]
            == {
                "sample": 9,
                "seconds": "3/2",
                "unit": "s",
                "full_export": {"baseline": 150, "candidate": 210},
                "short_export": {"baseline": None, "candidate": None},
            }
        )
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
    cite = pending._citation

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

    monkeypatch.setattr(pending, "_citation", interrupt)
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
    assert result.returncode == 1
    answer = json.loads(result.stdout)
    assert answer["status"] == "unavailable"
    assert answer["code"] == (
        "artifact_changed" if flag == "--stale" else "artifact_unavailable"
    )
    assert set(answer) == {"status", "code", "next_step"}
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
    cite = pending._citation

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

    monkeypatch.setattr(pending, "_citation", completed)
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
            args = {"turn_ref": connection.get_review()["turn_ref"]}
            if legacy:
                result = await session.call_tool("cite_moment", args)
                assert not result.is_error and "next_sample" not in result.structured_content
                assert result.structured_content["peak"]["candidate"] == 210
                assert (
                    pending.choose(connection, result.structured_content, accept=True)
                    == result.structured_content
                )
            else:
                for revision in (None, 1):
                    epochs = iter((0, revision))
                    pending.grant_revision = lambda epochs=epochs: next(epochs)
                    result = await session.call_tool("cite_moment", args)
                    assert result.is_error and "next_sample" not in result.structured_content
            pending.inspection = replace(pending.inspection)
            assert (await session.call_tool("cite_moment", args)).is_error
            assert "answer_review" not in {t.name for t in (await session.list_tools()).tools}
            assert (await session.call_tool("answer_review", {})).is_error
            assert not (await session.call_tool("get_review", {})).is_error
        tasks.cancel_scope.cancel()


@sdk
@pytest.mark.parametrize("flag", ["--missing", "--stale", "--without-frames"])
async def test_first_refusal_offers_the_same_remedy_offline(tmp_path, flag):
    import mcp

    server = mcp.StdioServerParameters(
        command=sys.executable, args=[SCRIPT, "--serve", flag], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        first = await client.call_tool("answer_review", {})
        assert first.is_error and first.structured_content == json.loads(first.content[0].text)
        answer = first.structured_content
        turn = answer.pop("turn_ref")
        review = (await client.call_tool("get_review", {})).structured_content
        assert turn == review["turn_ref"]
        if flag == "--without-frames":
            assert answer["code"] == "moment_unavailable"
            assert set(answer) == {"status", "code", "next_step", "follow_up"}
            assert answer["follow_up"] == {"tool": "inspect_check", "check_id": "arrival"}
            result = await client.call_tool(
                "inspect_check", {"turn_ref": turn, "check_id": "arrival"}
            )
            assert result.structured_content["turn_ref"] == turn
            assert result.structured_content["row"]["delta"] == -60
        else:
            assert answer == {
                "status": "unavailable",
                "code": review["evidence"]["code"],
                "next_step": review["evidence"]["next_step"],
            }
        offline = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, SCRIPT, "--answer", flag],
            cwd=tmp_path,
            capture_output=True,
            check=False,
        )
        assert offline.returncode == 1 and answer == json.loads(offline.stdout)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("change", ["turn", "project", "revision", "grant", "export"])
def test_recovery_withholds_reason_if_access_or_input_changes(tmp_path, monkeypatch, change):
    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    exported = launch.parent / "stop-02-export"
    exported.unlink()
    connection = ReviewConnection(launch, measurements=binding)
    epoch = 0
    pending.grant_revision = lambda: epoch
    original = pending.question

    def interrupt(current):
        nonlocal epoch
        value = original(current)
        assert value["evidence"]["status"] == "missing"
        if change == "turn":
            connection._turn = "new"
        elif change == "project":
            launch.write_text(launch.read_text().replace("movement", "other"))
        elif change == "revision":
            epoch = 1
        elif change == "grant":
            pending.incomplete = replace(
                pending.incomplete,
                incidents=replace(pending.incomplete.incidents, can_inspect=lambda _: False),
            )
        else:
            exported.write_bytes(b"changed")
        monkeypatch.setattr(pending, "question", original)
        return value

    monkeypatch.setattr(pending, "question", interrupt)
    assert answer_review(connection, pending) == UNAVAILABLE


@pytest.mark.parametrize("failure", ["artifact", "frames"])
@pytest.mark.parametrize("drift", ["recording", "turn"])
def test_recovery_requires_the_approved_recording_and_current_turn(
    tmp_path, monkeypatch, failure, drift
):
    from kinelab.answer import answer_review, missing_frames
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    if failure == "artifact":
        (launch.parent / "stop-02-export").unlink()
    else:
        pending.inspection = replace(pending.inspection, load=missing_frames)
    if drift == "recording":

        def mismatch(source):
            window = source.incidents.window.model_copy(update={"recording_id": "other"})
            return replace(
                source,
                incidents=replace(source.incidents, window=window, can_inspect=lambda _: True),
            )

        pending.inspection = mismatch(pending.inspection)
        pending.incomplete = mismatch(pending.incomplete)
    else:
        revisions = iter([0])

        def revision():
            if next(revisions, None) is None:
                connection._turn = "new"
            return 0

        pending.grant_revision = revision
    assert answer_review(connection, pending) == UNAVAILABLE


@pytest.mark.parametrize("case", ["ready", "artifact", "stale", "frames"])
@pytest.mark.parametrize("change", [None, "project", "permission"])
def test_final_revision_read_closes_the_answer_snapshot(tmp_path, monkeypatch, case, change):
    from kinelab.answer import answer_review, missing_frames
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    if case == "artifact":
        (launch.parent / "stop-02-export").unlink()
    elif case == "stale":
        (launch.parent / "stop-02-export").write_bytes(b"changed")
    elif case == "frames":
        pending.inspection = replace(pending.inspection, load=missing_frames)
    reads = 0
    epoch = 0
    get_review = connection.get_review

    observed = []

    def revision():
        nonlocal reads
        reads += 1
        if reads == 2 and change:
            old, new = (
                ("movement", "other")
                if change == "project"
                else ('permitted_reviews = ["stop"]', "permitted_reviews = []")
            )
            launch.write_text(launch.read_text().replace(old, new))
            observed.append(get_review()["status"])
        return epoch

    def review():
        nonlocal epoch
        if reads == 2:
            epoch += 1
        return get_review()

    pending.grant_revision = revision
    monkeypatch.setattr(connection, "get_review", review)
    result = answer_review(connection, pending)
    if change:
        assert observed == ["unavailable"]
        assert result == UNAVAILABLE
    else:
        assert result != UNAVAILABLE
    assert reads == 2 and epoch == 0


@pytest.mark.parametrize("bad_grouping", ["unapproved", "exception"])
def test_missing_export_needs_a_valid_group_grant(tmp_path, monkeypatch, bad_grouping):
    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    (launch.parent / "stop-02-export").unlink()
    grouping = binding.support.grouping
    if bad_grouping == "unapproved":
        grouping = grouping.model_copy(
            update={"approved": grouping.approved + grouping.approved}
        )

    def authorize():
        if bad_grouping == "exception":
            raise RuntimeError("private-secret")
        return grouping

    support = replace(binding.support, grouping=grouping, authorize=authorize)
    connection = ReviewConnection(launch, measurements=replace(binding, support=support))
    assert answer_review(connection, pending) == UNAVAILABLE


@pytest.mark.parametrize("changed_after_citation", [False, True])
def test_next_sample_after_an_earlier_peak(tmp_path, monkeypatch, changed_after_citation):
    from kinelab.answer import answer_review
    from kinelab.context import ReviewConnection
    from kinelab.inspection_pack import Comparison

    monkeypatch.syspath_prepend("examples")
    from investigate import preview, sample, summary

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    full = pending.inspection
    original = full.load(full.incidents.window)
    pack = Comparison.model_validate_json(original.model_dump_json().replace('"210"', '"0"'))
    events = pack.candidate.recording.events
    incidents = replace(
        full.incidents,
        load=lambda _: events,
        events_sha256=sha256(events.model_dump_json().encode()).hexdigest(),
    )
    pending.inspection = replace(
        full, incidents=incidents, digest=pack.digest(), load=lambda _: pack
    )
    if changed_after_citation:
        cite = pending._citation

        def change_last_sample(*args):
            nonlocal pack
            result = cite(*args)
            if pack is not original:
                assert result["next_sample"]["full_export"]["candidate"] == 0
                pack = original
            return result

        monkeypatch.setattr(pending, "_citation", change_last_sample)
        assert answer_review(connection, pending) == UNAVAILABLE
        assert pack is original and pending.selection == 9
        return
    answer = answer_review(connection, pending)
    citation = pending.cite(connection, answer["turn_ref"])
    assert citation["peak"]["sample"] == 8
    assert answer["next_sample"]["full_export"] == {"baseline": 150, "candidate": 0}
    assert answer["next_sample"]["short_export"]["candidate"] is None
    lines = summary(preview(connection, pending))
    assert any(
        "frame 9" in line and "3/2 s" in line and "candidate 0 s" in line for line in lines
    )
    assert pending.selection == 9


def test_withdrawal_blocks_citation_and_return(tmp_path, monkeypatch):
    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    offer = pending.cite(connection, turn)
    assert offer["status"] == "ready"
    pending.grant_revision = lambda: None
    assert pending.choose(connection, offer, accept=True)["status"] == "unavailable"
    assert pending.selection == 9
    assert pending.cite(connection, turn)["status"] == "unavailable"
