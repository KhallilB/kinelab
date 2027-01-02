import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

EXAMPLES = Path("examples").resolve()


def run(root, script, *args, check=True, note=None):
    return subprocess.run(
        [sys.executable, str(EXAMPLES / script), *args],
        cwd=root,
        check=check,
        capture_output=True,
        text=True,
        input=note,
    )


def draft(root):
    path = root / "draft.json"
    run(root, "character_draft.py", "--lean", "1", "--seconds", "5/4", "--save", path)
    return ["--draft", str(path), sha256(path.read_bytes()).hexdigest()]


def test_owner_reopens_the_exact_version_and_supersedes_it(tmp_path):
    approval = draft(tmp_path)

    def owner(*args, **kwargs):
        return run(tmp_path, "kept.py", *approval, *args, **kwargs)

    preview = json.loads(owner("--preview").stdout)
    assert preview["point"] == "head" and preview["ticks"] == [7, 8]
    assert preview["draft"] != preview["original"]
    keep = owner("--choose", "Keep", "--after", "new", note="Check the reach.\n").stdout.strip()
    assert len(keep) == 64
    saved = json.loads(owner("--show", keep).stdout)
    assert saved == {**preview, "choice": "Keep", "note": "Check the reach."}
    discarded = owner("--choose", "Discard", "--after", keep, note="Too far.").stdout.strip()
    for args in (
        ("--choose", "Keep", "--after", "new"),
        ("--choose", "Keep", "--after", keep),
        ("--show", keep),
        ("--choose", "Keep", "--after", discarded),
    ):
        result = owner(*args, check=False, note=" \n" if discarded in args else "Private")
        assert result.returncode == 1 and not result.stdout
        assert "Private" not in result.stderr and str(tmp_path) not in result.stderr
    assert json.loads(owner("--show", discarded).stdout)["choice"] == "Discard"
    assert len(list(tmp_path.glob("decisions-*/*.json"))) == 2
    assert sha256(Path(approval[1]).read_bytes()).hexdigest() == approval[2]


def test_only_a_current_shared_keep_can_start_another_comparison(tmp_path):
    import asyncio

    import pytest

    mcp = pytest.importorskip("mcp")
    approval = draft(tmp_path)

    def choose(choice, head):
        return run(
            tmp_path,
            "kept.py",
            *approval,
            "--choose",
            choice,
            "--after",
            head,
            note="Private reason",
        ).stdout.strip()

    receipt = choose("Keep", "new")
    saved = json.loads(run(tmp_path, "kept.py", *approval, "--show", receipt).stdout)

    def snapshot():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    async def session(*options, active=False):
        params = mcp.StdioServerParameters(
            command=sys.executable,
            args=[str(EXAMPLES / "investigate.py"), "--serve", *options],
            cwd=str(tmp_path),
        )
        async with mcp.stdio_client(params) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()

            async def tools():
                return {tool.name for tool in (await client.list_tools()).tools}

            async def ask(name, **fields):
                result = await client.call_tool(name, fields)
                assert not result.is_error, result
                data = result.structured_content
                for hidden in (receipt, "Private reason", str(tmp_path), "owner"):
                    assert hidden not in json.dumps(data)
                return data

            turn = (await ask("answer_review"))["turn_ref"]
            name = "list_kept_versions"
            if not active:
                assert name not in await tools()
                assert (await client.call_tool(name, {"turn_ref": turn})).is_error
                return
            available = await tools()
            assert {name, "inspect_proposal", "propose_variations"} <= available
            assert "inspect_character" not in available
            assert (await client.call_tool(name, {"turn_ref": "old"})).is_error
            [item] = (await ask(name, turn_ref=turn))["versions"]
            assert item["original"] == saved["original"]
            assert item["draft"] == saved["draft"]
            scope = {"turn_ref": turn, "draft_ref": item["draft_ref"]}
            result = await ask("propose_variations", **scope, goal="less_travel")
            assert result["parent"] == saved["draft"]
            fields = dict(scope, proposal_ref=result["choices"][0]["proposal_ref"])
            row = await ask("inspect_proposal", **fields)
            entry = next(
                m for m in row["measurements"] if m["point"] == "head" and m["side"] == "entry"
            )
            assert entry["parent"] == saved["draft_travel"]
            assert entry["original"] == saved["original_travel"]
            assert snapshot() == before
            choose("Revise", receipt)
            assert name not in await tools()
            assert (await client.call_tool("inspect_proposal", fields)).is_error
            assert (await ask("answer_review"))["turn_ref"] == turn

    before = snapshot()
    args = ["--kept", *approval[1:], receipt, "--variations"]
    asyncio.run(session(*approval))
    asyncio.run(session(*args, active=True))
    asyncio.run(session(*args))
