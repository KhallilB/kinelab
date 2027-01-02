import asyncio
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

EXAMPLES = Path("examples").resolve()


def test_chat_can_recheck_one_draft_until_the_file_changes(tmp_path):
    pytest.importorskip("mcp")
    path = tmp_path / "courier.json"
    result = subprocess.check_output(
        [
            sys.executable,
            str(EXAMPLES / "character_draft.py"),
            "--lean",
            "1",
            "--save",
            str(path),
        ],
        cwd=tmp_path,
        text=True,
    )
    assert "Sample 7 · 7/6 s · head gap 0.148 m" in result
    asyncio.run(check_draft(path))


async def check_draft(path):
    import mcp

    original = path.read_bytes()
    digest = sha256(original).hexdigest()
    server = mcp.StdioServerParameters(
        command=sys.executable,
        args=[str(EXAMPLES / "investigate.py"), "--serve", "--draft", str(path), digest],
        cwd=str(path.parent),
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()

        async def listed():
            return {tool.name: tool for tool in (await client.list_tools()).tools}

        async def ask(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content
            return result.structured_content

        name = "inspect_character"
        assert (await listed())[name].annotations.read_only_hint
        answer = await ask("answer_review")
        turn = answer["turn_ref"]
        summary = await ask(name, turn_ref=turn)
        assert summary["samples"] == [7, 8, 9] and summary["settings"]["lean"] == 1
        args = {"turn_ref": turn, "draft_ref": summary["draft_ref"], "sample": 7}
        detail = await ask(name, **args)
        assert detail["source"] == answer["source"] and detail["seconds"] == "7/6"
        assert detail["unit"] == "m" and detail["limitation"]
        head = next(j for j in detail["joints"] if j["name"] == "head")
        assert head["gap"] == pytest.approx(0.148)
        assert head["draft_travel"] is head["reference_travel"] is None
        assert path.read_bytes() == original
        assert (await client.call_tool(name, args | {"save": "draft"})).is_error
        changed = json.loads(original)
        changed["settings"]["lean"] = 0
        path.write_text(json.dumps(changed))
        assert name not in await listed()
        path.write_bytes(original)
        assert name not in await listed()
        refusal = await client.call_tool(name, args)
        assert refusal.is_error and refusal.structured_content["status"] == "unavailable"
        assert "joints" not in refusal.content[0].text
        assert await ask("answer_review") == answer
    assert list(path.parent.iterdir()) == [path] and path.read_bytes() == original


@pytest.mark.parametrize("revision", [None, 1])
def test_launch_requires_one_continuous_grant(tmp_path, monkeypatch, revision):
    monkeypatch.syspath_prepend(str(EXAMPLES))
    from investigate import approved_character, sample

    from kinelab import summary
    from kinelab.context import ReviewConnection

    launch, binding, pending = sample(tmp_path / "inputs")
    connection = ReviewConnection(launch, measurements=binding)
    path = tmp_path / "courier.json"
    path.write_bytes(b"{}")
    expected = [] if revision is None else [path.name]
    pending.grant_revision = lambda: revision
    reads = []
    real_read = summary._read

    def watch(root, name, limit):
        nonlocal revision
        if name == path.name:
            revision = 3
            reads.append(name)
        return real_read(root, name, limit)

    monkeypatch.setattr(summary, "_read", watch)
    approval = (str(path), sha256(path.read_bytes()).hexdigest())
    host = approved_character(launch, connection, pending, approval)
    assert reads == expected
    assert host is None
