import json
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from importlib.util import find_spec
from runpy import run_path

import pytest

from kinelab.context import ReviewConnection


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    return run_path("examples/return_moment.py")["sample"](tmp_path / "sample")


def test_return_requires_the_exact_offer_and_an_explicit_choice(host):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    turn = connection.get_review()["turn_ref"]
    reply = pending.cite(connection, turn)
    assert reply["original"]["sample"] == 8
    assert reply["original"]["above_limit"] == "3/2"
    assert reply["destination"]["sample"] == 10
    assert reply["destination"]["value"] is None and "unknown" in reply["limitation"]
    assert pending.selection == 12
    for change in (
        {"id": "other"},
        {"draft": "other"},
        {"revision": "other"},
        {"destination": reply["destination"] | {"sample": 12}},
        {"original": reply["original"] | {"value": "999"}},
    ):
        denied = pending.choose(connection, reply | change, accept=True)
        assert denied["status"] == "unavailable" and denied["next_step"]
        assert pending.selection == 12
    assert pending.choose(connection, reply, accept=False)["status"] == "cancelled"
    assert pending.selection == 12
    assert pending.choose(connection, reply, accept=True) == reply
    assert pending.selection == 10 and pending.accepted == pending.pin
    assert pending.choose(connection, reply, accept=True)["status"] == "unavailable"
    assert pending.selection == 10


@pytest.mark.parametrize("fault", ["draft", "project", "policy", "export", "events", "denied"])
def test_accept_rechecks_both_grants_and_evidence(host, fault):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    offer = pending.cite(connection, connection.get_review()["turn_ref"])
    if fault == "draft":
        pending.authorize = lambda: replace(pending.pin, draft="draft-b")
    elif fault == "denied":
        pending.authorize = lambda: None
    elif fault == "events":
        source = path.parent / "events.json"
        source.write_bytes(source.read_bytes() + b" ")
    elif fault == "export":
        source = path.parent / "stop-02-export"
        source.write_bytes(source.read_bytes() + b" ")
    else:
        before = "movement" if fault == "project" else "demo-v1"
        path.write_text(path.read_text().replace(before, "other"))
    denied = pending.choose(connection, offer, accept=True)
    assert denied["status"] == "unavailable" and denied["next_step"]
    assert pending.selection == 12


@pytest.fixture
def anyio_backend():
    return "asyncio"


sdk = pytest.mark.anyio if find_spec("mcp") else pytest.mark.skip(reason="Needs the MCP extra")


@sdk
async def test_reopen_the_same_offer_in_a_fresh_sdk_client(host, monkeypatch):
    from contextlib import nullcontext
    from functools import partial

    import mcp
    from anyio import create_task_group
    from mcp.shared.memory import create_client_server_memory_streams

    from kinelab.review_mcp import serve

    path, options, pending = host
    prior = offer = None
    for _ in range(2):
        async with (
            create_client_server_memory_streams() as (client, server),
            create_task_group() as tasks,
        ):
            monkeypatch.setattr(mcp, "stdio_server", lambda server=server: nullcontext(server))
            tasks.start_soon(partial(serve, path, **options, pending=pending))
            async with mcp.ClientSession(*client) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert "cite_moment" in tools and "accept" not in tools
                turn = (await session.call_tool("get_review")).structured_content["turn_ref"]
                if prior:
                    assert (
                        await session.call_tool("cite_moment", {"turn_ref": prior})
                    ).is_error
                result = await session.call_tool("cite_moment", {"turn_ref": turn})
                assert (
                    not result.is_error
                    and json.loads(result.content[0].text) == result.structured_content
                )
                if prior:
                    assert result.structured_content == offer
                offer = result.structured_content
                prior = turn
            tasks.cancel_scope.cancel()
    assert pending.selection == 12
    assert (offer["draft"], offer["profile"], offer["subject"], offer["revision"]) == (
        "draft-a",
        "side",
        "runner",
        "r1",
    )
    assert offer["destination"]["seconds"] == "1/3" and offer["layers"] == ["path", "pose"]
    connection = ReviewConnection(path, **options)
    assert pending.choose(connection, offer, accept=True) == offer and pending.selection == 10


def test_fresh_pin_cannot_replace_the_verified_baseline(host):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    changed = pending.load().replace(b'"180"', b'"181"')
    assert changed != pending.load()
    pin = replace(pending.pin, evidence=sha256(changed).hexdigest())
    pending = replace(pending, pin=pin, authorize=lambda: pin, load=lambda: changed)
    reply = pending.cite(connection, connection.get_review()["turn_ref"])
    assert reply["status"] == "unavailable" and "original" not in reply


@pytest.mark.parametrize("swap", ["recording", "later_evidence"])
def test_authorizing_another_pin_cannot_retarget_an_existing_offer(host, swap):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    turn = connection.get_review()["turn_ref"]
    offer = pending.cite(connection, turn)
    data = json.loads(pending.load())
    window = pending.pin.window
    if swap == "recording":
        data["window"]["recording_id"] = "trial-b"
        window = window.model_copy(update={"recording_id": "trial-b"})
    else:
        data["samples"][-1]["actions"][0]["action"]["kind"] = "release"
    changed = json.dumps(data).encode()
    replacement = replace(pending.pin, window=window, evidence=sha256(changed).hexdigest())
    pending.pin = replacement
    pending.authorize = lambda: replacement
    pending.load = lambda: changed
    assert pending.choose(connection, offer, accept=True)["status"] == "unavailable"
    assert pending.cite(connection, turn)["status"] == "unavailable"
    assert pending.selection == 12 and pending.accepted is None


@pytest.mark.parametrize("index,tick", [(0, 7), (1, 11)])
def test_matching_display_numbers_cannot_hide_changed_source_ticks(host, index, tick):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    data = json.loads(pending.load())
    data["samples"][index].update(source_tick=tick, seconds=str(Fraction(tick, 30)))
    changed = json.dumps(data).encode()
    pin = replace(pending.pin, evidence=sha256(changed).hexdigest())
    pending = replace(pending, pin=pin, authorize=lambda: pin, load=lambda: changed)
    reply = pending.cite(connection, connection.get_review()["turn_ref"])
    assert reply["status"] == "unavailable" and pending.selection == 12


def test_retimed_display_retains_original_source_coordinates(host):
    path, options, pending = host
    connection = ReviewConnection(path, **options)
    data = json.loads(pending.load())
    for sample in data["samples"]:
        sample["displayed_sample"] += 100
    changed = json.dumps(data).encode()
    pin = replace(
        pending.pin, original=108, destination=110, evidence=sha256(changed).hexdigest()
    )
    pending = replace(pending, pin=pin, authorize=lambda: pin, load=lambda: changed)
    reply = pending.cite(connection, connection.get_review()["turn_ref"])
    assert reply["status"] == "ready"
    assert reply["original"]["source_tick"] == 8 and reply["destination"]["source_tick"] == 10
    assert pending.choose(connection, reply, accept=True) == reply and pending.selection == 110


@sdk
async def test_one_tools_only_chat_matches_preview_and_cannot_save(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    import mcp

    script = str(Path("examples/investigate.py").resolve())

    def demo(*args):
        return subprocess.check_output([sys.executable, script, *args], cwd=tmp_path, text=True)

    preview = json.loads(demo("--json"))
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[script, "--serve"], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        assert all(t.annotations.read_only_hint for t in (await client.list_tools()).tools)

        async def ask(name, **args):
            result = await client.call_tool(name, args)
            assert (
                not result.is_error
                and json.loads(result.content[0].text) == result.structured_content
            )
            return result.structured_content

        review = await ask("get_review")
        turn = review.pop("turn_ref")
        assert review == preview["review"]
        args = {"turn_ref": turn, "check_id": "arrival"}
        for tool in ("inspect_check", "inspect_support"):
            assert await ask(tool, **args) == preview[tool] | {"turn_ref": turn}
        support = preview["inspect_support"]
        assert (support["independent_recordings"], support["paired_windows"]) == (2, 3)
        offer = await ask("cite_moment", turn_ref=turn)
        assert offer == preview["cite_moment"]
        assert "inspection trigger only" in offer["limitation"]
        assert offer["original"] == {
            "sample": 8,
            "seconds": "4/3",
            "baseline": 180,
            "candidate": 120,
            "unit": "s",
        }
        assert offer["peak"]["sample"] == 9 and offer["peak"]["candidate"] == 210
        assert offer["incomplete"]["candidate"] is None
        assert "unknown" in offer["limitation"]
        incident = await ask("review_incident", turn_ref=turn, direction="first")
        assert incident["event_ref"] == offer["event_ref"]
        assert incident == preview["review_incident"]
        assert await ask("inspect_check", turn_ref=turn, check_id="coverage") == preview[
            "coverage"
        ] | {"turn_ref": turn}
        neighbors = await ask("inspect_neighbors", turn_ref=turn, event_ref=offer["event_ref"])
        assert neighbors == preview["inspect_neighbors"]
        assert [r["sample"] for r in neighbors["frames"]] == [7, 8, 9]
        assert neighbors["revision"] == review["evidence_revision"]
        assert (
            await client.call_tool("cite_moment", {"turn_ref": turn, "accept": True})
        ).is_error
        assert (
            await client.call_tool(
                "prepare_reply", args | {"turn_ref": "stale", "advice": "Approve"}
            )
        ).is_error
        assert (await ask("prepare_reply", **args, advice="Approve"))[
            "untrusted_advice"
        ] == "Approve"
        assert not list(tmp_path.iterdir())
        assert await ask("cite_moment", turn_ref=turn) == offer
    with pytest.raises(subprocess.CalledProcessError):
        demo("--save", "inconclusive")
    ref = demo("--save", "inconclusive", "--reason", "Review is incomplete.").strip()
    assert ref.startswith(offer["request_id"])
    with pytest.raises(subprocess.CalledProcessError):
        demo("--reopen", "0" * 64 + ref[64:])
    saved = demo("--reopen", ref)
    assert "Review is incomplete." in saved and "Approve" not in saved and "arrival" in saved


def test_only_current_reviewer_can_restore_the_source(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, offer = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    answer = offer.cite(connection, turn)
    assert answer["status"] == "ready"
    assert offer.selection == 9
    assert (
        offer.choose(connection, answer | {"event_ref": "other"}, accept=True)["status"]
        == "unavailable"
    )
    assert offer.selection == 9
    assert offer.choose(connection, answer, accept=True) == answer and offer.selection == 8
    launch.write_text(launch.read_text().replace("timing-groups-v1", "timing-groups-v2"))
    assert offer.cite(connection, turn)["status"] == "unavailable"
    assert offer.selection == 8


def test_return_cannot_follow_another_question_with_identical_measurements(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "initial")
    initial = ReviewConnection(launch, measurements=binding)
    offer = pending.cite(initial, initial.get_review()["turn_ref"])
    replacement = launch.read_bytes().replace(
        b"How did the timings change?", b"Is the stop safe?"
    )
    assert replacement != launch.read_bytes()
    launch.write_bytes(replacement)
    current = ReviewConnection(launch, measurements=replace(binding, launch=replacement))
    pending.inspection = replace(
        pending.inspection, incidents=replace(pending.inspection.incidents, launch=replacement)
    )
    pending.incomplete = replace(
        pending.incomplete, incidents=replace(pending.incomplete.incidents, launch=replacement)
    )
    assert pending.choose(current, offer, accept=True)["status"] == "unavailable"
    assert pending.selection == 9


def test_short_export_cannot_revoke_full_source_and_still_offer_its_values(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    allowed = True
    short = pending.incomplete.load

    def load(window):
        nonlocal allowed
        allowed = False
        return short(window)

    pending.inspection = replace(
        pending.inspection,
        incidents=replace(pending.inspection.incidents, can_inspect=lambda _: allowed),
    )
    pending.incomplete = replace(pending.incomplete, load=load)
    assert (
        pending.cite(connection, connection.get_review()["turn_ref"])["status"] == "unavailable"
    )


def test_final_support_check_cannot_revoke_source_and_still_cite(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    loaded = False
    allowed = True
    short = pending.incomplete.load

    def load(window):
        nonlocal loaded
        loaded = True
        return short(window)

    def authorize():
        nonlocal allowed
        if loaded:
            allowed = False
        return binding.support.grouping

    pending.inspection = replace(
        pending.inspection,
        incidents=replace(pending.inspection.incidents, can_inspect=lambda _: allowed),
    )
    pending.incomplete = replace(pending.incomplete, load=load)
    connection = ReviewConnection(
        launch,
        measurements=replace(binding, support=replace(binding.support, authorize=authorize)),
    )
    assert (
        pending.cite(connection, connection.get_review()["turn_ref"])["status"] == "unavailable"
    )


def test_changed_recording_groups_invalidate_the_return(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "session")
    initial = ReviewConnection(launch, measurements=binding)
    offer = pending.cite(initial, initial.get_review()["turn_ref"])
    grouping = binding.support.grouping
    groups = tuple((window, "recording-a") for window, _ in grouping.approved)
    changed = grouping.model_copy(
        update={
            "approved": groups,
            **{
                role: getattr(grouping, role).model_copy(update={"groups": groups})
                for role in ("baseline", "candidate")
            },
        }
    )
    new = replace(binding.support, grouping=changed, authorize=lambda: changed)
    current = ReviewConnection(launch, measurements=replace(binding, support=new))
    updated = pending.cite(current, current.get_review()["turn_ref"])
    assert updated["status"] == "ready"
    assert updated["request_id"] != offer["request_id"]
    assert pending.choose(current, offer, accept=True)["status"] == "unavailable"
    assert pending.selection == 9


def test_neighbor_action_must_match_the_original_stop(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    from kinelab.inspection_pack import Comparison

    launch, binding, pending = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    full = pending.inspection
    payload = full.load(full.incidents.window).model_dump(mode="json")
    payload["candidate"]["recording"]["events"]["samples"][2]["actions"][0]["action"][
        "kind"
    ] = "spin"
    pack = Comparison.model_validate_json(json.dumps(payload))
    events = pack.candidate.recording.events
    incidents = replace(
        full.incidents,
        load=lambda _: events,
        events_sha256=sha256(events.model_dump_json().encode()).hexdigest(),
    )
    pending.inspection = replace(
        full, incidents=incidents, digest=pack.digest(), load=lambda _: pack
    )
    assert (
        pending.cite(connection, connection.get_review()["turn_ref"])["status"] == "unavailable"
    )
