import json
import os
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

EXAMPLE = Path(__file__).parents[1] / "examples" / "verified-run"


@contextmanager
def connection(original, *, consent):
    directory = original.parent
    trial = directory / "trial.json"
    settings = json.loads(original.read_text())
    settings["mcpServers"]["trial"] = {
        "command": sys.executable,
        "args": ["-m", "kinelab.review_mcp", "--launch", str(directory / "review.toml")],
    }
    print("Preview: keep other and add trial (kinelab.review_mcp, verified-run, stdio).")
    if not consent:
        yield trial
        return
    try:
        trial.write_text(json.dumps(settings))
        yield trial
    finally:
        trial.unlink(missing_ok=True)


@pytest.fixture
def original():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "original.json"
        path.write_text('{"mcpServers":{"other":{"command":"unused","args":["keep"]}}}')
        yield path


def test_preview_keeps_the_original_and_creates_no_trial(original):
    before = original.read_bytes()
    with connection(original, consent=False) as config:
        assert not config.exists()
    assert original.read_bytes() == before


def test_rollback_after_interruption(original):
    before = original.read_bytes()
    with pytest.raises(InterruptedError), connection(original, consent=True) as config:
        assert set(json.loads(config.read_text())["mcpServers"]) == {"other", "trial"}
        raise InterruptedError
    assert not config.exists()
    assert original.read_bytes() == before


def inspect_server(config, *method, expected=0):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(config.parent),
        "MCP_INSPECTOR_SECRET_STORE": "memory",
    }
    args = [
        "mcp-inspector",
        "--cli",
        "--config",
        str(config),
        "--server",
        "trial",
        "--format",
        "json",
        "--method",
        *method,
    ]
    with subprocess.Popen(
        args, env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as client:
        try:
            output, errors = client.communicate(timeout=30)
            with pytest.raises(ProcessLookupError):
                os.killpg(client.pid, 0)
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(client.pid, signal.SIGKILL)
            raise
    assert client.returncode == expected, errors
    if expected:
        return json.loads(errors.splitlines()[-1])["error"]
    return json.loads(output)["result"]


@pytest.mark.skipif(
    os.environ.get("KINELAB_TRY_INSPECTOR") != "yes",
    reason="Requires explicit consent to launch Inspector",
)
def test_temporary_inspector_connection(original):
    before = original.read_bytes()
    launch = original.parent / "review.toml"
    shutil.copyfile(EXAMPLE / "projects.toml", original.parent / "projects.toml")
    shutil.copyfile(EXAMPLE / "review.toml", launch)
    with connection(original, consent=True) as config:
        assert inspect_server(config, "initialize")["serverInfo"]["name"] == "kinelab"
        tools = inspect_server(config, "tools/list")["tools"]
        assert {tool["name"] for tool in tools} == {"overview", "get_review"}
        call = ("tools/call", "--tool-name", "get_review")
        review = inspect_server(config, *call)["structuredContent"]
        assert review["status"] == "ready"
        assert (review["selection"], review["sample"], review["unit"]) == ("stop", 8, "frame")
        assert review["completeness"] == "incomplete"
        launch.write_text(launch.read_text().replace('["stop", "turn"]', "[]"))
        assert inspect_server(config, *call, expected=5)["code"] == "tool_not_found"
    assert not config.exists()
    assert original.read_bytes() == before
