import asyncio
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

EXAMPLES = Path("examples").resolve()


def test_one_stop_with_separately_approved_follow_ups(tmp_path):
    pytest.importorskip("mcp")

    def run(script, *args):
        return subprocess.check_output(
            [sys.executable, str(EXAMPLES / script), *args], cwd=tmp_path, text=True
        ).strip()

    def stop(*args):
        return run("investigate.py", *args)

    report = tmp_path / "study.json"
    digest = run("model_chat.py", "--prepare", report)
    offline = json.loads(run("model_chat.py", report, "--approve", digest))
    draft = tmp_path / "draft.json"
    run("character_draft.py", "--lean", "1", "--save", draft)
    note = stop("--save", "inconclusive", "--reason", "Review is incomplete.")
    before = stop("--reopen", note)
    stop("--share", note)
    args = [
        str(EXAMPLES / "investigate.py"),
        "--serve",
        "--model",
        str(report),
        digest,
        "--draft",
        str(draft),
        sha256(draft.read_bytes()).hexdigest(),
        "--decision",
        note,
    ]
    asyncio.run(check_follow_ups(args, report, offline, lambda action: stop(action, note)))
    assert before == stop("--reopen", note)
    asyncio.run(check_new_session(args, tmp_path))


async def check_new_session(args, root):
    import mcp

    server = mcp.StdioServerParameters(command=sys.executable, args=args, cwd=str(root))
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        note = await client.call_tool("get_decision", {})
        assert note.structured_content["choice"] == "inconclusive"


async def check_follow_ups(args, report, offline, sharing):
    import mcp

    server = mcp.StdioServerParameters(
        command=sys.executable, args=args, cwd=str(report.parent)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()

        async def names():
            return {t.name for t in (await client.list_tools()).tools}

        async def ask(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content
            return result.structured_content

        assert {
            "answer_review",
            "inspect_character",
            "get_decision",
            "model_comparison",
        } <= await names()
        answer = await ask("answer_review")
        turn = answer["turn_ref"]
        summary = await ask("inspect_character", turn_ref=turn)
        sample = {"turn_ref": turn, "draft_ref": summary["draft_ref"], "sample": 8}
        pose = await ask("inspect_character", **sample)
        assert pose["source"] == answer["source"] and "lean" in pose["held"]
        validation = await ask("model_comparison", turn_ref=turn, view="validation")
        assert validation == offline["validation"] | {"turn_ref": turn}
        assert (await ask("get_decision"))["reason"] == "Review is incomplete."

        await asyncio.to_thread(sharing, "--revoke")
        assert "get_decision" not in await names()
        denied = await client.call_tool("get_decision", {})
        assert denied.is_error and "incomplete" not in denied.content[0].text
        assert await ask("model_comparison", turn_ref=turn, view="validation") == validation
        assert await ask("inspect_character", **sample) == pose
        assert await ask("answer_review") == answer

        await asyncio.to_thread(sharing, "--share")
        assert "get_decision" not in await names()
        assert (await client.call_tool("get_decision", {})).is_error

        original = report.read_bytes()
        report.write_bytes(original + b" ")
        report.write_bytes(original)
        assert "model_comparison" not in await names()
        denied = await client.call_tool("model_comparison", {"turn_ref": turn})
        assert denied.is_error and "cohorts" not in denied.content[0].text
        assert await ask("inspect_character", **sample) == pose
        assert await ask("answer_review") == answer


def test_shared_choice_does_not_reopen_on_a_new_grant(tmp_path):
    from types import SimpleNamespace

    from kinelab.decision_record import SharedDecision

    reference = "f" * 64
    grant = tmp_path / f"{reference}.shared"

    def renew():
        grant.unlink(missing_ok=True)
        grant.write_text(reference)

    def current(connection, ref):
        if connection == "renew":
            renew()
        return {"status": "ready", "reason": "Review is incomplete."}

    history = SimpleNamespace(root=tmp_path, _current=current)
    absent = SharedDecision(history, reference)
    renew()
    original = SharedDecision(history, reference)
    assert original.read("same")["status"] == "ready"
    for reader, call in ((absent, "same"), (original, "renew"), (original, "same")):
        result = reader.read(call)
        assert result["code"] == "decision_unavailable" and "reason" not in result
    assert SharedDecision(history, reference).read("same")["status"] == "ready"


@pytest.mark.parametrize("value", [None, 0, "f" * 63, "f" * 64, "a" * 64])
def test_invalid_share_never_opens_the_history(tmp_path, value):
    from types import SimpleNamespace

    from kinelab.decision_record import SharedDecision

    path = tmp_path / f"{value}.shared"
    if value == "a" * 64:
        path.write_text("b" * 64)
    else:
        path.mkdir()
    history = SimpleNamespace(root=tmp_path, _current=lambda *_: pytest.fail("Opened history"))
    assert SharedDecision(history, value).read(None)["code"] == "decision_unavailable"
