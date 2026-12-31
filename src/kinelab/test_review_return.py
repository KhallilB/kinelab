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
