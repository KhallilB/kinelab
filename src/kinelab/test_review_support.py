import json
import subprocess
import sys
from dataclasses import replace
from importlib.util import find_spec
from runpy import run_path

import pytest

from kinelab.context import ReviewConnection

EXAMPLE = "examples/review_support.py"
sdk = pytest.mark.anyio if find_spec("mcp") else pytest.mark.skip(reason="Needs the MCP extra")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def terminal():
    return json.loads(subprocess.check_output([sys.executable, EXAMPLE, "--json"], text=True))


@sdk
async def test_one_conversation_counts_recordings_once(terminal):
    import mcp

    server = mcp.StdioServerParameters(command=sys.executable, args=[EXAMPLE, "--serve"])
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        assert "inspect_support" in {t.name for t in (await client.list_tools()).tools}
        review = (await client.call_tool("get_review")).structured_content
        turn = review["turn_ref"]
        coverage = await client.call_tool(
            "inspect_check", {"turn_ref": turn, "check_id": "coverage"}
        )
        assert coverage.structured_content["summary"]["coverage"]["expected"] == 3
        args = {"turn_ref": turn, "check_id": "arrival"}
        measured = (await client.call_tool("inspect_check", args)).structured_content
        assert measured["row"]["baseline"] == 3 and measured["row"]["candidate"] == 2
        support = await client.call_tool("inspect_support", args)
        answer = support.structured_content
        assert answer == json.loads(support.content[0].text)
        assert (answer["paired_windows"], answer["independent_recordings"]) == (3, 2)
        assert answer["limitation"] and answer["next_step"]
        assert all(
            name not in support.content[0].text
            for name in ("recording-a", "retry", "departure", "stop-01")
        )
        assert answer == terminal | {"turn_ref": turn}
        for edit in ({"check_id": "departure"}, {"check_id": "coverage"}, {"groups": []}):
            refused = await client.call_tool("inspect_support", args | edit)
            assert (
                refused.is_error and "independent_recordings" not in refused.model_dump_json()
            )
        reply = await client.call_tool(
            "prepare_reply", args | {"advice": "Check the recording."}
        )
        assert (
            reply.structured_content["facts"] == measured
            and reply.structured_content["next_step"]
        )


@pytest.mark.parametrize(
    "fault", ["missing", "swap", "groups", "bytes", "revoke", "old_turn", "changed_policy"]
)
def test_unverified_support_stays_unknown(tmp_path, monkeypatch, fault):
    monkeypatch.syspath_prepend("examples")
    path, binding = run_path(EXAMPLE)["sample"](tmp_path / "example")
    grant = binding.support.grouping
    if fault == "missing":
        grant = grant.model_copy(
            update={
                "candidate": grant.candidate.model_copy(
                    update={"groups": grant.candidate.groups[:-1]}
                )
            }
        )
    if fault == "swap":
        grant = grant.model_copy(update={"baseline": grant.candidate})
    if fault == "groups":
        grant = grant.model_copy(
            update={"approved": tuple((w, "one") for w, _ in grant.approved)}
        )
    support = replace(binding.support, grouping=grant, authorize=lambda: grant)
    binding = replace(binding, support=support)
    connection = ReviewConnection(path, measurements=binding)
    args = {"turn_ref": connection.get_review()["turn_ref"], "check_id": "arrival"}
    if fault in {"bytes", "revoke", "old_turn", "changed_policy"}:
        assert connection.inspect_support(**args)["independent_recordings"] == 2
        if fault == "bytes":
            source = path.parent / "stop-02-export"
            source.write_bytes(source.read_bytes() + b" ")
        elif fault == "revoke":
            grant = None
        elif fault == "old_turn":
            connection = ReviewConnection(path, measurements=binding)
        else:
            path.write_text(path.read_text().replace("demo-v1", "demo-v2"))
    refused = connection.inspect_support(**args)
    assert refused["status"] == "unavailable" and refused["next_step"]
    assert set(refused) == {"status", "code", "next_step"}


def test_repeat_window_cannot_replace_the_selected_window(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    path, binding = run_path(EXAMPLE)["sample"](tmp_path / "example")
    connection = ReviewConnection(path, measurements=replace(binding, window_id="retry"))
    turn = connection.get_review()["turn_ref"]
    args = {"turn_ref": turn, "check_id": "arrival"}
    assert "row" not in connection.inspect_check(**args)
    assert "independent_recordings" not in connection.inspect_support(**args)


@pytest.mark.parametrize("change", ["revoke", "replace"])
def test_group_grant_changes_while_verifying_receipts(tmp_path, monkeypatch, change):
    monkeypatch.syspath_prepend("examples")
    path, binding = run_path(EXAMPLE)["sample"](tmp_path / "example")
    grant = binding.support.grouping
    support = replace(binding.support, authorize=lambda: grant)
    connection = ReviewConnection(path, measurements=replace(binding, support=support))
    turn = connection.get_review()["turn_ref"]
    read = connection._coverage

    def verify():
        nonlocal grant
        evidence = read()
        grant = None if change == "revoke" else grant.model_copy(update={"check_id": "delay"})
        return evidence

    monkeypatch.setattr(connection, "_coverage", verify)
    refused = connection.inspect_support(turn_ref=turn, check_id="arrival")
    assert refused["status"] == "unavailable" and refused["next_step"]
    assert set(refused) == {"status", "code", "next_step"}


@pytest.mark.parametrize("grouped", [False, True])
def test_samples_must_cover_the_approved_windows_before_discovery(
    tmp_path, monkeypatch, grouped
):
    monkeypatch.syspath_prepend("examples")
    root = tmp_path / "example"
    if grouped:
        path, binding = run_path(EXAMPLE)["sample"](root)
    else:
        path, options = run_path("examples/resume_review.py")["sample"](root, "complete")
        binding = options["measurements"]
    preview = binding.inputs["preview"]
    samples = tuple(
        sample.model_copy(update={"interval_id": "other"})
        if sample.interval_id == "stop"
        else sample
        for sample in preview.choices.samples
    )
    binding.inputs["preview"] = replace(
        preview, choices=preview.choices.model_copy(update={"samples": samples})
    )
    connection = ReviewConnection(path, measurements=binding)
    assert connection.inspection_ids() == ["coverage"]
