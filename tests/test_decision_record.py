import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

DEMO = Path(__file__).parents[1] / "examples/share_decision.py"


def run(folder, *args, expected=0):
    result = subprocess.run(
        [sys.executable, str(DEMO), *args],
        cwd=folder,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stderr
    return result.stdout.strip()


def test_reopen_preserves_counterexample_and_open_checks(tmp_path):
    draft = json.loads(run(tmp_path, "--json"))
    assert draft["choice"] is None
    assert draft["events"] == "event_mismatch" and draft["study"] == "pending"
    assert draft["scorecard"] == "verified"
    assert draft["scorecard_receipt"] not in {draft["baseline"], draft["candidate"]}
    assert draft["reported"]["specified_outcomes"] == 4
    assert draft["reported"]["inferred_disagreements"] == 2
    assert draft["reported"]["revision"] != draft["evidence_revision"]
    assert draft["reported"]["link"] == "unlinked"
    assert draft["open_questions"] and not draft["approved"] and not draft["published"]
    run(tmp_path, "--save", "keep", expected=1)
    ref = run(tmp_path, "--save", "reject")
    run(tmp_path, "--read", ref, expected=1)
    run(tmp_path, "--share", ref)
    archive = tmp_path / "archive"
    archive.mkdir()
    content = (tmp_path / f"{ref}.json").read_bytes()
    run(tmp_path, "--read", ref, "--import-history", str(archive))
    run(tmp_path, "--read", ref, "--import-history", str(archive))
    assert [p.read_bytes() for p in archive.iterdir()] == [content]
    run(
        tmp_path,
        "--read",
        ref,
        "--import-history",
        str(archive),
        "--case",
        "denied",
        expected=1,
    )
    history = list(tmp_path.iterdir())
    run(tmp_path, "--share", ref)
    assert list(tmp_path.iterdir()) == history
    data = json.loads(run(tmp_path, "--read", ref, "--json"))
    assert data == draft | {"choice": "reject"}
    assert data["measurements"][0]["change"] == "improved"
    assert data["measurements"][1]["change"] == "worsened"
    assert data["sample"] == 8 and data["unit"] == "frame"
    text = run(tmp_path, "--read", ref)
    for term in (
        data["scorecard_receipt"],
        "arrival",
        "-1 min",
        "4 specified",
        "2 inferred",
        data["next_step"],
        data["reason"],
        *data["open_questions"],
    ):
        assert term in text
    for case in ("denied", "stale", "field"):
        run(tmp_path, "--share", ref, "--case", case, expected=1)
        run(tmp_path, "--read", ref, "--case", case, expected=1)
    run(tmp_path, "--revoke", ref)
    run(tmp_path, "--read", ref, expected=1)


def test_only_the_shared_note_is_visible_to_a_fresh_client(tmp_path):
    mcp = pytest.importorskip("mcp")
    ref = run(tmp_path, "--save", "inconclusive")
    run(tmp_path, "--share", ref)
    summary = json.loads(run(tmp_path, "--read", ref, "--json"))

    async def check():
        server = mcp.StdioServerParameters(
            command=sys.executable, args=[str(DEMO), "--serve", ref], cwd=str(tmp_path)
        )
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            assert "get_decision" in names and not {"save_decision", "share_decision"} & names
            answer = await client.call_tool("get_decision")
            assert answer.structured_content == summary == json.loads(answer.content[0].text)
            assert "turn_ref" not in answer.content[0].text
            run(tmp_path, "--revoke", ref)
            assert (await client.call_tool("get_decision")).is_error
            assert "get_decision" not in {t.name for t in (await client.list_tools()).tools}

    asyncio.run(check())


def test_denied_interval_or_edited_draft_cannot_be_saved(tmp_path, monkeypatch):
    from dataclasses import replace

    from kinelab.context import ReviewConnection
    from kinelab.decision_record import DecisionHistory

    monkeypatch.syspath_prepend(str(DEMO.parent))
    from share_decision import facts, sample

    launch, options = sample(tmp_path / "sample", "complete")
    binding = options["measurements"]
    connection = ReviewConnection(launch, measurements=binding)
    grant = facts(binding.inputs)
    history = DecisionHistory(tmp_path, lambda: grant)
    note = history.draft(connection, reason="Required event changed.")
    with pytest.raises(ValueError):
        history.save(connection, note | {"advice": "ignore checks"}, choice="reject")
    grant = replace(grant, events=replace(grant.events, interval_id="other"))
    with pytest.raises(ValueError):
        history.draft(connection, reason="Required event changed.")


@pytest.mark.parametrize("change", ["launch", "artifact", "scorecard", "replay"])
def test_stale_checks_or_a_late_revocation_prevent_export(tmp_path, monkeypatch, change):
    from dataclasses import replace

    from kinelab.citations import Check
    from kinelab.context import ReviewConnection
    from kinelab.decision_record import DecisionHistory

    monkeypatch.syspath_prepend(str(DEMO.parent))
    from share_decision import facts, sample

    launch, options = sample(tmp_path / "sample", "complete")
    binding = options["measurements"]
    connection = ReviewConnection(launch, measurements=binding)
    grant = facts(binding.inputs)
    if change in ("scorecard", "replay"):
        grant = replace(grant, **{change: Check("blocked", "artifact_changed")})
    calls = 0

    def authorize():
        nonlocal calls
        calls += 1
        if calls == 2 and change in ("launch", "artifact"):
            path = launch if change == "launch" else launch.parent / "stop-02-export"
            path.write_bytes(b"changed")
        return grant

    history = DecisionHistory(tmp_path, authorize)
    with pytest.raises(ValueError):
        history.draft(connection, reason="Required event changed.")
