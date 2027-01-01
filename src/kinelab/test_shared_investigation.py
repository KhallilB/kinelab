import json
import shutil
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")
SCRIPT = str(Path("examples/investigate.py").resolve())


@pytest.fixture
def anyio_backend():
    return "asyncio"


def operator(root, *args):
    return subprocess.check_output([sys.executable, SCRIPT, *args], cwd=root, text=True).strip()


@pytest.mark.anyio
async def test_new_chat_can_verify_the_stop_after_sharing_ends(tmp_path):
    ref = operator(tmp_path, "--save", "inconclusive", "--reason", "Review is incomplete.")
    offline = json.loads(operator(tmp_path, "--answer"))
    operator(tmp_path, "--share", ref)
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[SCRIPT, "--serve", "--decision", ref], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert all(t.annotations.read_only_hint for t in tools)
        assert "get_decision" in {t.name for t in tools}
        note = (await client.call_tool("get_decision", {})).structured_content
        assert note["choice"] == "inconclusive" and note["reason"] == "Review is incomplete."
        assert note["measurements"] == [offline["measurement"]]
        assert note["sample"] == offline["frame"] == 8
        assert note["limitation"] in offline["limitations"]
        assert all(
            value not in json.dumps(note) for value in (ref[:64], ref[64:], str(tmp_path))
        )
        assert note["schema"] == "decision-record-v1"
        for name in ("save_decision", "share_decision", "revoke_decision", "return_to_moment"):
            assert (await client.call_tool(name, {})).is_error
        operator(tmp_path, "--revoke", ref)
        refused = await client.call_tool("get_decision", {})
        assert refused.is_error
        assert set(refused.structured_content) == {"status", "code", "next_step"}
        assert "get_decision" not in {t.name for t in (await client.list_tools()).tools}
        answer = (await client.call_tool("answer_review", {})).structured_content
        turn = answer.pop("turn_ref")
        assert answer == offline
        follow = answer["follow_up"]
        frames = await client.call_tool(
            follow["tool"], {"turn_ref": turn, "event_ref": follow["event_ref"]}
        )
        assert frames.structured_content["frames"][-1]["sample"] == 9


@pytest.mark.anyio
async def test_decision_requires_current_source_and_grant(tmp_path):
    ref = operator(tmp_path, "--save", "reject", "--reason", "Review is incomplete.")
    for bad in ("../" + ref, "0" * 64 + ref[64:], ref[:64] + "0" * 64):
        with pytest.raises(subprocess.CalledProcessError):
            operator(tmp_path, "--share", bad)
    assert not list(tmp_path.rglob("*.shared"))

    async def denied(selected, *flags):
        server = mcp.StdioServerParameters(
            command=sys.executable,
            args=[SCRIPT, "--serve", "--decision", selected, *flags],
            cwd=str(tmp_path),
        )
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            result = await client.call_tool("get_decision", {})
            assert result.is_error
            assert result.structured_content["code"] == "decision_unavailable"
            assert "Review is incomplete." not in result.content[0].text
            if "--without-frames" in flags:
                answer = (await client.call_tool("answer_review", {})).structured_content
                assert answer["follow_up"] == {"tool": "inspect_check", "check_id": "arrival"}

    await denied(ref)
    operator(tmp_path, "--share", ref)
    await denied(ref, "--stale")
    await denied(ref, "--missing")
    await denied(ref, "--without-frames")
    other = "0" * 64
    shutil.copytree(tmp_path / ref[:64], tmp_path / other)
    await denied(other + ref[64:])
    folder = tmp_path / ref[:64]
    marker = folder / f"{ref[64:]}.shared"
    original = marker.rename(tmp_path / "grant")
    marker.symlink_to(original)
    await denied(ref)
    marker.unlink()
    original.rename(marker)
    moved = folder.rename(tmp_path / "backup")
    folder.symlink_to(moved)
    await denied(ref)
    for action in ("--share", "--revoke"):
        with pytest.raises(subprocess.CalledProcessError):
            operator(tmp_path, action, ref)
    folder.unlink()
    moved.rename(folder)
    (folder / f"{ref[64:]}.json").write_text("{}")
    await denied(ref)


@pytest.mark.parametrize(
    "args", [("--share", ""), ("--revoke", ""), ("--serve", "--decision", "")]
)
def test_empty_reference_is_rejected(tmp_path, args):
    with pytest.raises(subprocess.CalledProcessError):
        operator(tmp_path, *args)


@pytest.mark.parametrize(
    "change", ["export", "withdraw", "regrant", "last_check", "another_stop"]
)
def test_follow_up_rechecks_the_export_without_moving_or_writing(tmp_path, monkeypatch, change):
    from kinelab.context import ReviewConnection
    from kinelab.decision_record import SharedDecision

    monkeypatch.syspath_prepend(str(Path(SCRIPT).parent))
    from investigate import decision_history, decision_reference, sample

    monkeypatch.chdir(tmp_path)
    ref = operator(tmp_path, "--save", "reject", "--reason", "Review is incomplete.")
    operator(tmp_path, "--share", ref)
    request, reference = decision_reference(ref)
    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    revision = 0
    pending.grant_revision = lambda: revision
    history = decision_history(connection, binding, pending, request)
    shared = SharedDecision(history, reference)
    saved = {p: p.read_bytes() for p in history.root.iterdir()}
    assert shared.read(connection)["choice"] == "reject"
    if change == "export":
        (launch.parent / "stop-02-export").write_bytes(b"changed")
    elif change == "another_stop":
        from kinelab.inspection_pack import Comparison

        full = pending.inspection
        pack = full.load(full.incidents.window)
        changed = Comparison.model_validate_json(
            pack.model_dump_json().replace('"210"', '"250"')
        )
        events = changed.candidate.recording.events
        incidents = replace(
            full.incidents,
            load=lambda _: events,
            events_sha256=sha256(events.model_dump_json().encode()).hexdigest(),
        )
        pending.inspection = replace(
            full, incidents=incidents, digest=changed.digest(), load=lambda _: changed
        )
        other = pending.cite(connection, connection.get_review()["turn_ref"])
        assert other["peak"]["candidate"] == 250 and other["request_id"] != request
        copied = decision_history(connection, binding, pending, other["request_id"])
        shutil.copytree(history.root, copied.root)
        shared = SharedDecision(copied, reference)
    elif change == "withdraw":
        pending.grant_revision = lambda: None
    elif change == "last_check":
        from kinelab.decision_record import DecisionHistory

        draft = DecisionHistory.draft

        def withdraw(*args, **kwargs):
            nonlocal revision
            note = draft(*args, **kwargs)
            revision = None
            return note

        monkeypatch.setattr(DecisionHistory, "draft", withdraw)
    else:
        cite = pending.cite

        def regrant(*args):
            nonlocal revision
            result = cite(*args)
            revision = 2
            return result

        monkeypatch.setattr(pending, "cite", regrant)
    refused = shared.read(connection)
    assert refused["status"] == "unavailable" and "reason" not in refused
    if change == "another_stop":
        with pytest.raises(ValueError):
            copied.share(connection, reference)
    assert pending.selection == 9
    assert {p: p.read_bytes() for p in history.root.iterdir()} == saved


def test_saving_again_preserves_a_live_grant_but_never_revives_an_orphan(tmp_path):
    args = ("--save", "reject", "--reason", "Review is incomplete.")
    ref = operator(tmp_path, *args)
    operator(tmp_path, "--share", ref)
    folder = tmp_path / ref[:64]
    grant = folder / f"{ref[64:]}.shared"
    note = folder / f"{ref[64:]}.json"
    saved = {p: p.read_bytes() for p in folder.iterdir()}
    assert operator(tmp_path, *args) == ref
    assert {p: p.read_bytes() for p in folder.iterdir()} == saved
    note.unlink()
    with pytest.raises(subprocess.CalledProcessError):
        operator(tmp_path, *args)
    assert not note.exists() and grant.read_bytes() == saved[grant]
    operator(tmp_path, "--revoke", ref)
    assert operator(tmp_path, *args) == ref and not grant.exists()


def test_legacy_notes_can_be_reopened_but_require_a_new_save_to_share(tmp_path, monkeypatch):
    from kinelab.context import ReviewConnection
    from kinelab.decision_record import DecisionHistory

    monkeypatch.syspath_prepend(str(Path(SCRIPT).parent))
    from investigate import decision_history, sample

    monkeypatch.chdir(tmp_path)
    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    request = pending.cite(connection, connection.get_review()["turn_ref"])["request_id"]
    current = decision_history(connection, binding, pending, request)
    current.root.mkdir()
    old = DecisionHistory(current.root, current.authorize)
    draft = old.draft(connection, reason="Review is incomplete.")
    ref = request + old.save(connection, draft, choice="reject")
    assert "reject" in operator(tmp_path, "--reopen", ref)
    with pytest.raises(subprocess.CalledProcessError):
        operator(tmp_path, "--share", ref)
    assert not list(current.root.glob("*.shared"))
