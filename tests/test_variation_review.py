import asyncio
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

EXAMPLES = Path("examples").resolve()


def test_replay_same_request_check_one_change_then_replace_the_draft(tmp_path):
    pytest.importorskip("mcp")

    def run(script, *args, check=True):
        return subprocess.run(
            [sys.executable, str(EXAMPLES / script), *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=check,
        )

    draft = tmp_path / "draft.json"
    run("character_draft.py", "--lean", "1", "--seconds", "5/4", "--save", draft)
    original = draft.read_bytes()
    approve = ["--draft", str(draft), sha256(original).hexdigest()]
    output = run("investigate.py", *approve, "--propose", "less_travel").stdout
    offline = json.loads(output)
    assert offline["status"] == "ranked"
    assert [row["control"] for row in offline["candidates"]] == ["lean", "width"]
    request = tmp_path / "request.json"
    request.write_text(json.dumps(offline["request"]))
    assert (
        json.loads(run("investigate.py", *approve, "--replay-proposals", request).stdout)
        == offline
    )
    request.write_text(json.dumps({**offline["request"], "promote": True}))
    refused = run("investigate.py", *approve, "--replay-proposals", request, check=False)
    assert refused.returncode == 1 and not refused.stdout
    assert (
        refused.stderr == "Review unavailable. Check the original evidence and output path.\n"
    )
    assert draft.read_bytes() == original
    asyncio.run(compare_in_chat(draft, approve, offline))
    assert set(tmp_path.iterdir()) == {request, draft}


async def compare_in_chat(draft, approve, offline):
    import mcp

    args = [str(EXAMPLES / "investigate.py"), "--serve", *approve, "--variations"]
    params = mcp.StdioServerParameters(command=sys.executable, args=args, cwd=str(draft.parent))
    async with mcp.stdio_client(params) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()

        async def ask(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error
            return result.structured_content

        turn = (await ask("answer_review"))["turn_ref"]
        parent = await ask("inspect_character", turn_ref=turn)
        scope = {"turn_ref": turn, "draft_ref": parent["draft_ref"]}
        ranked = await ask("propose_variations", **scope, goal="less_travel")
        assert ranked["count"] == 2 and ranked["unit"] == offline["unit"]
        assert ranked["unknowns"] == offline["unknowns"]
        assert [r["travel"] for r in ranked["choices"]] == [
            c["travel"] for c in offline["candidates"]
        ]
        assert ranked == await ask("propose_variations", **scope, goal="less_travel")
        ref = ranked["choices"][0]["proposal_ref"]
        row = await ask("inspect_proposal", **scope, proposal_ref=ref)
        choice = offline["candidates"][0]
        assert row["settings"] == choice["settings"]
        entry = next(
            r for r in row["measurements"] if r["point"] == "head" and r["side"] == "entry"
        )
        step = await ask("inspect_character", **scope, sample=8)
        head = next(j for j in step["joints"] if j["name"] == "head")
        assert entry["parent"] == head["draft_travel"]
        assert entry["proposed"] == head["reference_travel"]
        for actual, old, new in zip(
            row["measurements"],
            offline["parent"]["transitions"],
            choice["evidence"]["transitions"],
            strict=True,
        ):
            assert actual["ticks"] == new["citation"]["ticks"]
            assert actual["point"] == new["citation"]["point"]
            assert actual["original"] == new["original"]
            assert actual["parent"] == old["draft"]
            assert actual["proposed"] == new["draft"]
        assert await ask("inspect_character", turn_ref=turn) == parent
        draft.write_bytes(draft.read_bytes() + b" ")
        assert "inspect_proposal" not in {t.name for t in (await client.list_tools()).tools}
        denied = await client.call_tool("inspect_proposal", {**scope, "proposal_ref": ref})
        assert denied.is_error and "measurements" not in denied.content[0].text
        assert (await ask("answer_review"))["turn_ref"] == turn


def test_deep_replay_uses_the_normal_refusal_without_disclosing_host_paths(tmp_path):
    draft = tmp_path / "draft.json"
    subprocess.run(
        [sys.executable, str(EXAMPLES / "character_draft.py"), "--save", draft],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    request = tmp_path / "request.json"
    request.write_text("[" * 4095 + "]" * 4095)
    refused = subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy,sys; sys.modules['_json']=None; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('investigate',run_name='__main__')",
            str(EXAMPLES),
            "--draft",
            draft,
            sha256(draft.read_bytes()).hexdigest(),
            "--replay-proposals",
            request,
        ],
        cwd=tmp_path,
        check=False,
        text=True,
        capture_output=True,
    )
    assert refused.returncode == 1 and not refused.stdout
    assert (
        refused.stderr == "Review unavailable. Check the original evidence and output path.\n"
    )
