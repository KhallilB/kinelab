import json
from dataclasses import replace
from importlib.util import find_spec

import pytest


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from repeat_comparison import sample

    return lambda case="complete": sample(tmp_path / "session", case)


def preview(repeat):
    connection = repeat.connection
    return repeat.preview(connection, turn_ref=connection.get_review()["turn_ref"])


def test_one_confirmation_creates_a_distinct_linked_result(host, tmp_path):
    repeat = host()
    original = repeat.connection.result()
    before = preview(repeat)
    assert before["changes"] == []
    assert before["baseline"]["source"] == "stop-01"
    assert before["previous"]["source"] == "stop-02"
    assert before["candidate"]["source"] == "stop-03"
    assert before["missing_samples"] == 0 and before["matched_samples"] == 3
    assert before["candidate"]["mapping"]["target_unit"] == "s"
    prompts = []

    def confirm(result):
        prompts.append(result)
        return True

    path = repeat.save(tmp_path, confirm)
    assert prompts == [before]
    saved = json.loads(path.read_text())
    assert saved == before and saved["parent"] == original["reference"]
    assert "turn_ref" not in saved
    assert repeat.connection.result() == original
    with pytest.raises(FileExistsError):
        repeat.save(tmp_path, confirm)
    assert json.loads(path.read_text()) == saved


def test_changed_clock_visible_before_cancel(host, tmp_path):
    repeat = host("clock")
    before = repeat.connection.result()
    result = preview(repeat)
    assert "timebase" in result["changes"]
    assert result["previous"]["mapping"]["timebase"]["denominator"] == 1
    assert result["candidate"]["mapping"]["timebase"]["denominator"] == 2
    assert repeat.save(tmp_path, lambda _: False) is None
    assert not list(tmp_path.glob("*.json"))
    assert repeat.connection.result() == before


def test_missing_samples_block_save_without_prompt(host, tmp_path):
    repeat = host("missing")
    result = preview(repeat)
    assert result["comparison"] == "blocked" and result["missing_samples"] == 1
    assert repeat.save(tmp_path, lambda _: pytest.fail("blocked")) is None
    assert not list(tmp_path.glob("*.json"))


def test_changes_during_confirmation_cannot_save(host, tmp_path):
    repeat = host()

    def confirm(_):
        (tmp_path / "session" / "stop-03-export").write_bytes(b"changed")
        return True

    assert repeat.save(tmp_path, confirm) is None
    assert not list(tmp_path.glob("*.json"))
    assert preview(repeat)["status"] == "unavailable"


def test_reject_another_parent_or_the_same_candidate(host):
    repeat = host()
    assert preview(replace(repeat, reference="0" * 128))["status"] == "unavailable"
    assert (
        preview(replace(repeat, candidate=repeat.original.choices.candidate))["status"]
        == "unavailable"
    )


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.skipif(not find_spec("mcp"), reason="Needs MCP extra")
@pytest.mark.anyio
async def test_same_chat_can_preview_but_never_save_or_switch_candidates(
    host, tmp_path, monkeypatch
):
    from contextlib import nullcontext
    from functools import partial

    import mcp
    from anyio import create_task_group
    from mcp.shared.memory import create_client_server_memory_streams

    from kinelab.review_mcp import _serve

    repeat = host("missing")
    policy = repeat.policy
    failed = False

    def authorize():
        if failed:
            import sqlite3

            raise sqlite3.OperationalError(str(tmp_path))
        return policy

    repeat = replace(repeat, authorize=authorize)
    expected = preview(repeat)
    async with (
        create_client_server_memory_streams() as (client, server),
        create_task_group() as tasks,
    ):
        monkeypatch.setattr(mcp, "stdio_server", lambda: nullcontext(server))
        tasks.start_soon(partial(_serve, repeat.connection, repeat=repeat))
        async with mcp.ClientSession(*client) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert all(tool.annotations.read_only_hint for tool in tools)
            assert "preview_repeat" in {tool.name for tool in tools}
            review = (await session.call_tool("get_review")).structured_content
            assert review["checks"] == ["coverage"] and review["measurements"] == []
            args = {"turn_ref": review["turn_ref"]}
            for extra in ({"save": True}, {"candidate": "other"}, {"turn_ref": "stale"}):
                assert (await session.call_tool("preview_repeat", args | extra)).is_error

            async def ask():
                response = await session.call_tool("preview_repeat", args)
                assert json.loads(response.content[0].text) == response.structured_content
                assert str(tmp_path) not in response.content[0].text
                return response.structured_content

            assert await ask() == expected
            path = tmp_path / "session" / "stop-03-export"
            data = path.read_bytes()
            path.write_bytes(b"private path")
            denied = await ask()
            assert denied["status"] == "unavailable" and "baseline" not in denied
            path.write_bytes(data)
            assert await ask() == expected
            failed = True
            assert await ask() == denied
            failed = False
            policy = None
            assert await ask() == denied
            assert (await session.call_tool("get_review")).structured_content == review
            assert not list(tmp_path.glob("*.json"))
        tasks.cancel_scope.cancel()


def test_changed_approval_revision_cannot_replace_saved_policy(host):
    repeat = host()
    new = replace(repeat.policy, revision="demo-v2")
    assert (
        preview(replace(repeat, policy=new, authorize=lambda: new))["status"] == "unavailable"
    )


@pytest.mark.skipif(not find_spec("mcp"), reason="Needs MCP extra")
@pytest.mark.anyio
async def test_stdio_clock_matches_local_preview_without_exposing_paths(tmp_path):
    import sys
    from pathlib import Path

    import mcp
    from anyio import run_process

    script = str(Path("examples/repeat_comparison.py").resolve())
    args = [script, "--clock"]
    local = json.loads(
        (await run_process([sys.executable, *args, "--json"], cwd=tmp_path)).stdout
    )
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[*args, "--serve"], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as session:
        await session.initialize()
        turn = (await session.call_tool("get_review", {})).structured_content["turn_ref"]
        result = await session.call_tool("preview_repeat", {"turn_ref": turn})
        assert not result.is_error
        remote = result.structured_content
        assert remote.pop("parent") != local.pop("parent")
        assert remote == local
        assert remote["previous"]["missing_samples"] == 0
        assert not list(tmp_path.iterdir())


def test_incompatible_evaluator_visible_and_blocked(host):
    repeat = host()
    changed = repeat.candidate.model_copy(update={"evaluator_sha256": "0" * 64})
    result = preview(replace(repeat, candidate=changed))
    assert result["comparison"] == "blocked"
    assert "evaluator_sha256" in result["changes"]


@pytest.mark.parametrize("change", ["revoke", "stop-03", "revised", "prior-profile", "stop-02"])
@pytest.mark.parametrize("save", [False, True])
def test_parent_recheck_cannot_invalidate_candidate_before_delivery(
    host, tmp_path, monkeypatch, change, save
):
    repeat = host("clock")
    coverage = repeat.connection._coverage
    read = repeat.read
    dirty = False
    armed = not save
    candidate_read = False

    def load(name):
        nonlocal candidate_read
        if name == "stop-03":
            candidate_read = True
        if dirty and name == change:
            return b"changed"
        return read("profile" if name == "prior-profile" else name)

    def verify():
        nonlocal dirty
        if armed and candidate_read:
            dirty = True
        return coverage()

    def confirm(_):
        nonlocal armed, candidate_read
        armed = True
        candidate_read = False
        return True

    profile = next(item for item in repeat.policy.sources if item.id == "profile")
    policy = replace(
        repeat.policy, sources=(*repeat.policy.sources, replace(profile, id="prior-profile"))
    )
    prior = repeat.original.choices.candidate.model_copy(update={"mapping_id": "prior-profile"})
    original = replace(
        repeat.original,
        choices=repeat.original.choices.model_copy(update={"candidate": prior}),
        candidate=replace(repeat.original.candidate, choice=prior),
    )
    repeat = replace(
        repeat,
        original=original,
        policy=policy,
        read=load,
        authorize=lambda: None if dirty and change == "revoke" else policy,
    )
    monkeypatch.setattr(repeat.connection, "_coverage", verify)
    if save:
        assert repeat.save(tmp_path, confirm) is None
        assert not list(tmp_path.glob("*.json"))
    else:
        assert preview(repeat)["status"] == "unavailable"
    assert dirty


@pytest.mark.parametrize("provider", ["authorize", "read"])
def test_provider_errors_are_redacted(host, provider, tmp_path):
    import sqlite3

    def fail(*args):
        raise sqlite3.OperationalError(str(tmp_path))

    repeat = replace(host(), **{provider: fail})
    result = preview(repeat)
    assert result["status"] == "unavailable"
    assert str(tmp_path) not in json.dumps(result)
    assert repeat.save(tmp_path, lambda _: pytest.fail("prompted")) is None
