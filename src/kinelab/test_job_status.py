import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from runpy import run_path

import pytest

from kinelab import execution
from kinelab.context import ReviewConnection
from kinelab.job_status import JobReview, job_status
from kinelab.publication import PublicationError

runner = run_path(str(Path(__file__).with_name("test_recovery.py")))


@pytest.fixture
def launch(tmp_path):
    (tmp_path / "synthetic-motion").write_bytes(b"demo")
    (tmp_path / "store").mkdir()
    (tmp_path / "projects.toml").write_text("""schema="projects-v1"
[projects.demo]
root="."
policy_version="v1"
capabilities=["coverage"]
""")
    path = tmp_path / "launch.toml"
    path.write_text(run_path(str(Path(__file__).with_name("test_context.py")))["LAUNCH"])
    return path


def approved(launch, state="completed"):
    service = runner["sample"](launch.parent)
    plan = service.preview()
    return JobReview(
        launch.read_bytes(),
        service,
        plan,
        launch.parent / "store",
        "one",
        lambda key: key == plan.fingerprint,
        lambda: state,
    )


def files(root):
    return {p: p.stat().st_mtime_ns for p in root.rglob("*")}


def command(root, *args):
    return subprocess.run(
        [sys.executable, "examples/job_status.py", str(root), *args],
        check=False,
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=True,
        timeout=10,
    )


@pytest.fixture
def lost_reply(tmp_path, monkeypatch):
    root = tmp_path / "sample"
    launches = []

    measure = execution._measure

    def count(data):
        launches.append(1)
        return measure(data)

    monkeypatch.setattr(execution, "_measure", count)
    monkeypatch.setattr("kinelab.publication._sync_directory", runner["lose_ack"])
    with pytest.raises(PublicationError, match="publication_unconfirmed"):
        run_path("examples/job_status.py")["sample"](root, start=True)
    assert len(launches) == 1
    return root


def test_lost_reply_reopens_one_saved_result(lost_reply):
    (run,) = lost_reply.glob("run-*")
    before = files(lost_reply)
    terminal = command(lost_reply, "--json")
    assert terminal.returncode == 0 and not terminal.stderr
    result = json.loads(terminal.stdout)
    assert result["state"] == "complete"
    assert result["receipt"] == run.name
    assert result["last_confirmed"] == "receipt_verified"
    assert files(lost_reply) == before


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("ready", "queued"),
        ("running", "active"),
        ("failed", "interrupted"),
        ("unknown", "unknown_effect"),
    ],
)
def test_host_states_never_submit_or_record_cancellation(launch, state, expected):
    before = files(launch.parent)
    result = job_status(ReviewConnection(launch), approved(launch, state))
    assert result["state"] == expected
    assert result["cancel_by"] == ("host" if expected in {"queued", "active"} else None)
    assert files(launch.parent) == before


def test_unacknowledged_effect_never_offers_retry(launch, monkeypatch):
    root = launch.parent
    job = approved(launch, "ready")
    connection = ReviewConnection(launch)

    def lose_publication(*args, **kwargs):
        raise PublicationError("publication_unconfirmed")

    monkeypatch.setattr("kinelab.execution.publish_receipt", lose_publication)
    with pytest.raises(PublicationError):
        runner["request"](root)
    (run,) = root.glob("run-*")
    assert (run / "bytes").exists()
    before = files(root)
    result = job_status(connection, job)
    assert result["state"] == "unknown_effect"
    assert result["action"] == "reconcile" and result["receipt"] is None
    assert files(root) == before


def test_receipt_changes_and_interruption_override_previous_success(launch):
    root = launch.parent
    saved = runner["request"](root)
    (root / saved.run_id / "bytes").write_bytes(b"changed")
    result = job_status(ReviewConnection(launch), approved(launch))
    assert result["state"] == "rejected" and result["receipt"] is None
    runner["request"](root, state="cancelled")
    assert job_status(ReviewConnection(launch), approved(launch))["state"] == "interrupted"


def test_approval_and_launch_must_still_match(launch):
    job = approved(launch)
    connection = ReviewConnection(launch)
    for denied in [replace(job, launch=b"other"), replace(job, is_approved=lambda _: False)]:
        assert job_status(connection, denied)["status"] == "unavailable"

    def revoke():
        launch.write_text(launch.read_text().replace('["gap", "later"]', "[]"))
        return "completed"

    assert job_status(connection, replace(job, host_state=revoke))["status"] == "unavailable"


def test_fresh_chat_clients_match_terminal_without_writes(lost_reply):
    mcp = pytest.importorskip("mcp")
    before = files(lost_reply)
    expected = json.loads(command(lost_reply, "--json").stdout)

    async def check():
        server = mcp.StdioServerParameters(
            command=sys.executable, args=["examples/job_status.py", str(lost_reply), "--serve"]
        )
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["job_status"].annotations.read_only_hint
            assert (await client.call_tool("job_status")).structured_content == expected
            for name, args in [
                ("cancel_job", {}),
                ("job_status", {"path": "hidden", "approved": True}),
            ]:
                error = await client.call_tool(name, args)
                assert error.is_error and "hidden" not in error.model_dump_json()

    asyncio.run(check())
    asyncio.run(check())
    assert files(lost_reply) == before


def test_sample_command_requires_explicit_start_and_preserves_one_result(tmp_path):
    root = tmp_path / "sample"
    missing = command(root, "--json")
    assert missing.returncode == 1 and not root.exists()
    assert command(root, "--start").returncode == 0
    before = files(root)
    assert command(root, "--start").returncode == 1
    data = json.loads(command(root, "--json").stdout)
    assert data["state"] == "complete"
    text = command(root).stdout
    for key in ("request_ref", "receipt", "last_confirmed", "next_step"):
        assert data[key] in text
    assert files(root) == before


def test_sample_server_rejects_substituted_launch_before_serving(lost_reply):
    launch = lost_reply / "launch.toml"
    launch.write_text(launch.read_text().replace("measurement", "other"))
    result = command(lost_reply, "--serve")
    assert result.returncode == 1 and not result.stdout


def test_job_cannot_follow_the_same_question_to_a_different_project(launch):
    job = approved(launch)
    other = runner["sample"](launch.parent, "other")
    denied = replace(job, service=other, plan=other.preview(), is_approved=lambda _: True)
    assert job_status(ReviewConnection(launch), denied)["status"] == "unavailable"


def test_running_host_cannot_reuse_a_request_for_another_plan(launch):
    runner["request"](launch.parent)
    (launch.parent / "synthetic-motion").write_bytes(b"new sample")
    result = job_status(ReviewConnection(launch), approved(launch, "running"))
    assert result["state"] == "rejected"
    assert result["last_confirmed"] == "unconfirmed" and result["cancel_by"] is None


def test_unreachable_host_cannot_confirm_submission(launch):
    def offline():
        raise ConnectionError

    result = job_status(ReviewConnection(launch), replace(approved(launch), host_state=offline))
    assert result["state"] == "unknown_effect"
    assert result["last_confirmed"] == "unconfirmed"


def test_input_change_during_lookup_withholds_receipt(launch):
    runner["request"](launch.parent)

    def change_input():
        (launch.parent / "synthetic-motion").write_bytes(b"new sample")
        return "completed"

    job = replace(approved(launch), host_state=change_input)
    result = job_status(ReviewConnection(launch), job)
    assert result["status"] == "unavailable" and "receipt" not in result
