import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.context import ReviewConnection


@pytest.fixture
def launch(tmp_path):
    source = Path(__file__).parents[1] / "examples" / "verified-run"
    path = shutil.copytree(source, tmp_path / "sample") / "inspect.toml"
    path.write_text(
        path.read_text().replace('alias = "partial"', 'alias = "partial"\ninclude_runs = true')
    )
    return path


def local(launch, *flags):
    result = subprocess.run(
        [sys.executable, "-m", "kinelab.tracking", "--launch", str(launch), *flags],
        check=False,
        capture_output=True,
        text=True,
    )
    assert not result.stderr
    return result.returncode, result.stdout


def test_two_fresh_clients_recover_the_same_verified_runs_as_the_terminal(launch):
    import asyncio

    mcp = pytest.importorskip("mcp")

    async def inspect():
        server = mcp.StdioServerParameters(
            command=sys.executable, args=["-m", "kinelab.review_mcp", "--launch", str(launch)]
        )
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            review = (await client.call_tool("get_review")).structured_content
            assert review["status"] == "ready"
            args = {"turn_ref": review["turn_ref"], "check_id": "coverage"}
            reply = await client.call_tool("inspect_check", args)
            assert not reply.is_error
            assert reply.structured_content == json.loads(reply.content[0].text)
            return reply.structured_content["runs"]

    files = [launch.with_name(name) for name in ("receipt.json", "alternate.json")]
    before = [path.read_bytes() for path in files]
    first = asyncio.run(inspect())
    assert first["status"] == "blocked"
    assert first["unit"] == "intervals"
    assert first["scope"] and first["limitation"] and first["next_step"]
    assert first["baseline"] == {
        "receipt_sha256": sha256(before[0]).hexdigest(),
        "expected": 1,
        "covered": 1,
        "missing": 0,
        "unexpected": 0,
        "changed": [],
    }
    assert first["candidate"] == {
        "receipt_sha256": sha256(before[1]).hexdigest(),
        "expected": 1,
        "covered": 0,
        "missing": 1,
        "unexpected": 1,
        "changed": [],
    }
    code, output = local(launch, "--json")
    assert code == 1
    assert asyncio.run(inspect()) == first == json.loads(output)
    code, text = local(launch)
    assert code == 1
    for field in ("scope", "limitation", "next_step", "unit"):
        assert first[field] in text
    for role in ("baseline", "candidate"):
        assert first[role]["receipt_sha256"] in text
    assert "1 missing" in text and "1 extra" in text
    for private in ("alternate.json", "stop-01", "motion.csv", str(launch.parent)):
        assert private not in output + text
    assert [path.read_bytes() for path in files] == before


def test_terminal_releases_matching_counts_only_when_approved(launch):
    matched = (
        launch.read_text().replace('"partial"', '"stop"').replace('"incomplete"', '"complete"')
    )
    launch.write_text(matched.replace("include_runs = true", ""))
    code, output = local(launch, "--json")
    assert code == 2 and json.loads(output)["code"] == "runs_unavailable"
    assert "receipt_sha256" not in output
    launch.write_text(matched)
    code, output = local(launch, "--json")
    assert code == 0
    runs = json.loads(output)
    assert runs["status"] == "matched" and runs["candidate"]["covered"] == 1


@pytest.mark.parametrize("change", ["grant", "removed", "changed", "opt_in"])
def test_recheck_cannot_reuse_old_counts_or_acquire_new_access(launch, change):
    approved = launch.read_text()
    if change == "opt_in":
        launch.write_text(approved.replace("include_runs = true", ""))
    connection = ReviewConnection(launch)
    args = {"turn_ref": connection.get_review()["turn_ref"], "check_id": "coverage"}
    result = connection.inspect_check(**args)
    assert ("runs" in result) == (change != "opt_in")
    if change == "grant":
        launch.write_text(approved.replace('["stop", "turn"]', "[]"))
    elif change == "removed":
        launch.with_name("alternate.json").unlink()
    elif change == "changed":
        launch.with_name("alternate.csv").write_text("private")
    else:
        launch.write_text(approved)
    refusal = connection.inspect_check(**args)
    assert refusal["next_step"] and "runs" not in refusal and "summary" not in refusal
    if change != "opt_in":
        code, output = local(launch, "--json")
        assert code != 0 and json.loads(output) == refusal
