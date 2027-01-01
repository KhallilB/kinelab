import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.context import ReviewConnection

EXAMPLE = "examples/approved_action.py"


def cli(root, *args):
    return json.loads(
        subprocess.check_output([sys.executable, EXAMPLE, str(root), *args], text=True)
    )


def test_only_operator_approval_can_launch_one_owned_evaluation(tmp_path):
    mcp = pytest.importorskip("mcp")
    root = tmp_path / "demo"
    preview = cli(root, "--init")
    ref = preview["request_ref"]
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[EXAMPLE, str(root), "--serve"]
    )

    async def chat():
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert {name for name, t in tools.items() if not t.annotations.read_only_hint} == {
                "submit_action"
            }
            turn = (await client.call_tool("get_review")).structured_content["turn_ref"]
            args = {"turn_ref": turn, "request_ref": ref}
            result = await client.call_tool("preview_action", {"turn_ref": turn})
            assert json.loads(result.content[0].text) == result.structured_content == preview
            for extra in ({"approval": "yes"}, {}):
                assert (await client.call_tool("submit_action", args | extra)).is_error
            assert not list(root.glob("run-*")) and not list((root / "receipts").iterdir())
            unsent = (await client.call_tool("action_status", args)).structured_content
            assert unsent["state"] == "unsent" and unsent["cancel_by"] is None
            assert unsent["action"] != "wait" and "approval" in unsent["next_step"]
            await asyncio.to_thread(cli, root, "--approve", ref)
            for change in ({"request_ref": "other"}, {"turn_ref": "old"}, {"approval": "yes"}):
                assert (await client.call_tool("submit_action", args | change)).is_error
            assert not list(root.glob("run-*"))
            await client.call_tool("submit_action", args)
            status = (await client.call_tool("action_status", args)).structured_content
            assert status["state"] == "complete" and status["request_ref"] == ref
            retry = await client.call_tool("submit_action", args)
            assert retry.structured_content == status
            assert str(root) not in retry.model_dump_json()

    asyncio.run(chat())
    assert [p.name for p in root.glob("run-*")] == ["run-" + ref]
    assert len(list((root / "receipts").rglob("*.json"))) == 1


@pytest.mark.parametrize("fault", ["expired", "caller", "input", "plan", "launch"])
def test_stale_grant_cannot_start_work(tmp_path, monkeypatch, fault):
    from kinelab.action_tools import ActionSession

    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "demo"
    preview = cli(root, "--init")
    action = run_path(EXAMPLE)["sample_action"](root)
    caller = action.caller
    grant = preview["request_ref"]
    action = replace(action, current_caller=lambda: caller, granted=lambda ref: ref == grant)
    launch = root / "launch.toml"
    connection = ReviewConnection(launch)
    turn = connection.get_review()["turn_ref"]
    session = ActionSession(connection, action)
    assert session.preview(turn) == preview
    if fault == "caller":
        caller = "visitor"
    elif fault == "expired":
        grant = None
    elif fault == "input":
        (root / "synthetic-motion").write_bytes(b"private")
    elif fault == "plan":
        monkeypatch.setattr(
            action.job.service, "preview", lambda: replace(action.job.plan, workload="other")
        )
    else:
        launch.write_bytes(launch.read_bytes() + b" ")
    refused = session.submit(turn, preview["request_ref"])
    assert refused["status"] == "unavailable" and refused["next_step"]
    assert set(refused) == {"status", "code", "next_step"}
    assert not list(root.glob("run-*")) and not list((root / "receipts").iterdir())


def test_fresh_host_tracks_an_existing_job_after_grant_expires(tmp_path, monkeypatch):
    from kinelab import execution
    from kinelab.action_tools import ActionSession

    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "demo"
    preview = cli(root, "--init")
    ref = preview["request_ref"]
    cli(root, "--approve", ref)
    action = run_path(EXAMPLE)["sample_action"](root)
    calls = []
    measure = execution._measure

    def counted(data):
        calls.append(data)
        return measure(data)

    monkeypatch.setattr(execution, "_measure", counted)
    for _ in range(2):
        connection = ReviewConnection(root / "launch.toml")
        session = ActionSession(connection, action)
        turn = connection.get_review()["turn_ref"]
        assert session.submit(turn, ref)["status"] == "unavailable"
        assert session.preview(turn) == preview
        assert session.submit(turn, ref)["state"] == "complete"
    assert len(calls) == 1
    (root / "operator.json").write_text(json.dumps({"request_ref": ref, "expires": 0}))
    assert session.submit(turn, ref)["status"] == "unavailable"
    assert session.status(turn, ref)["state"] == "complete"
    assert len(calls) == 1


def test_approval_cannot_overwrite_an_unrelated_file(tmp_path):
    root = tmp_path / "demo"
    ref = cli(root, "--init")["request_ref"]
    other = tmp_path / "unrelated"
    other.write_text("unchanged")
    (root / "operator.json").symlink_to(other)
    cli(root, "--approve", ref)
    assert other.read_text() == "unchanged"
    assert not (root / "operator.json").is_symlink()


def test_a_link_to_approval_is_not_an_operator_grant(tmp_path, monkeypatch):
    from kinelab.action_tools import ActionSession

    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "demo"
    ref = cli(root, "--init")["request_ref"]
    cli(root, "--approve", ref)
    record = root / "operator.json"
    record.symlink_to(record.rename(tmp_path / "other"))
    action = run_path(EXAMPLE)["sample_action"](root)
    connection = ReviewConnection(root / "launch.toml")
    session = ActionSession(connection, action)
    turn = connection.get_review()["turn_ref"]
    session.preview(turn)
    assert session.submit(turn, ref)["status"] == "unavailable"
    assert not list(root.glob("run-*"))


@pytest.mark.parametrize(
    "expiry",
    ['0,"expires":1e400', '0,"expires":{valid}', "1e400", "Infinity", "1e200", '"{valid}"'],
)
def test_invalid_expiration_never_claims_work(tmp_path, monkeypatch, expiry):
    from time import time

    from kinelab.action_tools import ActionSession

    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "demo"
    ref = cli(root, "--init")["request_ref"]
    invalid = expiry.format(valid=time() + 60)
    (root / "operator.json").write_text(f'{{"request_ref":"{ref}","expires":{invalid}}}')
    connection = ReviewConnection(root / "launch.toml")
    session = ActionSession(connection, run_path(EXAMPLE)["sample_action"](root))
    turn = connection.get_review()["turn_ref"]
    session.preview(turn)
    assert session.submit(turn, ref)["status"] == "unavailable"
    assert not list(root.glob("run-*")) and not list((root / "receipts").iterdir())


@pytest.mark.parametrize("stage", ["preview", "status", "submit"])
def test_caller_switch_during_last_provider_read(tmp_path, monkeypatch, stage):
    from kinelab import execution
    from kinelab.action_tools import ActionSession

    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "demo"
    ref = cli(root, "--init")["request_ref"]
    action = run_path(EXAMPLE)["sample_action"](root)
    connection = ReviewConnection(root / "launch.toml")
    caller = action.caller
    turn = connection.get_review()["turn_ref"]
    service = action.job.service
    initial = service.preview
    remaining = 2 if stage == "status" else 1
    grants = None

    def switch():
        nonlocal caller, remaining
        result = initial()
        remaining -= 1
        if remaining == 0:
            caller = "visitor"
        return result

    def granted(key):
        nonlocal caller, grants
        if grants is not None:
            grants += 1
            if grants == 2:
                caller = "visitor"
        return key == ref

    session = ActionSession(
        connection, replace(action, current_caller=lambda: caller, granted=granted)
    )
    if stage != "preview":
        session.preview(turn)
    if stage == "submit":
        from kinelab.admission import Admission

        use = Admission.use

        def read(*args, **kwargs):
            nonlocal grants
            result = use(*args, **kwargs)
            grants = 0
            return result

        monkeypatch.setattr(Admission, "use", read)
        monkeypatch.setattr(
            execution, "_measure", lambda _: pytest.fail("launched after caller changed")
        )
        result = session.submit(turn, ref)
        assert caller == "visitor"
    else:
        monkeypatch.setattr(service, "preview", switch)
        result = session.preview(turn) if stage == "preview" else session.status(turn, ref)
    assert result["status"] == "unavailable"
