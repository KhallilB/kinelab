import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

EXAMPLES = Path("examples").resolve()
CHOICE = "inspect_character_choice"
HAND = "inspect_hand_measurements"


def test_reconnect_to_read_a_renewed_choice(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(EXAMPLES))
    from character_choices import book

    decisions = book(tmp_path, "turn")
    first, _, _, last = decisions.source().transitions
    private = decisions.save(decisions.prepare(first, choice="Keep", note="Other note"))
    saved = decisions.save(decisions.prepare(last, choice="Discard", note="Hand turns back"))
    command = [
        sys.executable,
        str(EXAMPLES / "character_follow_up.py"),
        str(tmp_path),
        "turn",
        "last",
    ]

    def host(*args):
        return subprocess.run([*command, *args], check=False, capture_output=True, text=True)

    assert host("--share", private.reference).returncode != 0
    assert host("--share", saved.reference).returncode == 0
    asyncio.run(check_session(command, host, saved))
    assert decisions.history() == (private, saved)


async def check_session(command, host, saved):
    import mcp

    server = mcp.StdioServerParameters(command=command[0], args=[*command[1:], "--serve"])
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()

        async def ask(name, **args):
            result = await client.call_tool(name, args)
            assert json.loads(result.content[0].text) == result.structured_content
            assert "Other note" not in str(result) and command[2] not in str(result)
            return result.structured_content

        async def tools():
            items = (await client.list_tools()).tools
            assert all(t.annotations.read_only_hint for t in items)
            return {t.name for t in items}

        assert await tools() == {"overview", "get_review", CHOICE, HAND}
        review = await ask("get_review")
        assert review["sample"] == 21 and review["unit"] == "tick"
        turn = review["turn_ref"]
        for name in (CHOICE, HAND):
            assert (await ask(name, turn_ref="other"))["status"] == "unavailable"
            assert (await ask(name, turn_ref=turn, save=True))["status"] == "invalid_request"
        choice = await ask(CHOICE, turn_ref=turn)
        assert choice["choice"] == "Discard" and choice["note"] == saved.note
        assert choice["transition"] == saved.transition.model_dump(mode="json")
        measurements = await ask(HAND, turn_ref=turn)
        assert measurements["ticks"] == [20, 21, 22]
        assert measurements["positions_cm"] == {
            "original": [-1, 0, 2],
            "turn": [-1, 3, -2],
            "steady": [-1, 1, 2],
        }
        assert measurements["transitions"] == [*choice["neighbors"], choice["transition"]]
        assert "Discard" not in str(measurements) and saved.note not in str(measurements)
        assert host("--revoke").returncode == 0
        for renewed in (False, True):
            if renewed:
                assert host("--share", saved.reference).returncode == 0
            assert await ask(CHOICE, turn_ref=turn) == {"status": "unavailable"}
            assert CHOICE not in await tools()
            assert await ask(HAND, turn_ref=turn) == measurements


def test_unshared_chat_keeps_only_current_hand_evidence(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES))
    from character_choices import book, evidence
    from character_follow_up import CharacterFollowUp, connection, shared_reader

    decisions = book(tmp_path, "steady")
    approved = decisions.source()
    review = connection(tmp_path, "courier-steady-first", 11, approved.draft)
    turn = review.get_review()["turn_ref"]
    hand = evidence("first")
    follow_up = CharacterFollowUp(
        review,
        "steady",
        "first",
        approved,
        decisions.source,
        hand,
        lambda: hand,
        shared_reader(decisions, tmp_path / "courier-steady-first.share", "first"),
    )
    assert follow_up.read(review, turn, choice=True) == {"status": "unavailable"}
    assert follow_up.read(review, turn, choice=False)["ticks"] == (10, 11, 12)
    hand["positions_cm"] = {"steady": (1,)}
    assert follow_up.read(review, turn, choice=False) == {"status": "unavailable"}


@pytest.fixture
def sharing(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES))
    from character_choices import book
    from character_follow_up import shared_reader

    decisions = book(tmp_path, "turn")
    row = decisions.source().transitions[-1]
    item = decisions.save(decisions.prepare(row, choice="Revise", note="Check the exit"))
    grant = tmp_path / "courier-turn-last.share"
    grant.write_text(item.reference + " " + "a" * 64)
    return decisions, grant, shared_reader(decisions, grant, "last")


def test_restoring_same_marker_cannot_reactivate_reader(sharing):
    _, grant, read = sharing
    approved = grant.read_bytes()
    grant.unlink()
    grant.write_bytes(approved)
    with pytest.raises(ValueError, match="decision_unavailable"):
        read()


@pytest.mark.parametrize("suffix", ["\n", "+" + "1" * 63, "z" * 64])
def test_noncanonical_marker_never_opens_history(sharing, suffix, monkeypatch):
    from character_follow_up import shared_reader

    decisions, grant, _ = sharing
    data = grant.read_text()
    grant.write_text(data + suffix if suffix == "\n" else data[:-64] + suffix)
    monkeypatch.setattr(type(decisions), "share", lambda *_: pytest.fail("opened history"))
    assert shared_reader(decisions, grant, "last") is None


@pytest.mark.parametrize("recording", ["first", "last"])
@pytest.mark.parametrize("series", ["original", "turn", "steady"])
@pytest.mark.parametrize("change", ["sign", "extra", "count"])
def test_only_approved_signed_series_can_leave_the_host(
    tmp_path, monkeypatch, recording, series, change
):
    from copy import deepcopy

    monkeypatch.syspath_prepend(str(EXAMPLES))
    from character_choices import book, evidence
    from character_follow_up import CharacterFollowUp, connection

    decisions = book(tmp_path, "turn")
    source = decisions.source()
    hand = deepcopy(evidence(recording))
    review = connection(tmp_path, f"courier-turn-{recording}", hand["ticks"][1], source.draft)
    turn = review.get_review()["turn_ref"]
    session = CharacterFollowUp(
        review,
        "turn",
        recording,
        source,
        decisions.source,
        evidence(recording),
        lambda: hand,
        None,
    )
    assert session.read(review, turn, choice=False)["status"] == "ready"
    if change == "sign":
        hand["positions_cm"][series] = tuple(-x for x in hand["positions_cm"][series])
    elif change == "extra":
        hand["positions_cm"]["private"] = hand["positions_cm"][series]
    else:
        hand["reversals"][series] ^= 1
    assert session.read(review, turn, choice=False) == {"status": "unavailable"}


@pytest.mark.parametrize("withdraw", ["launch", "marker"])
def test_withdrawal_during_choice_read_discards_result(
    sharing, tmp_path, monkeypatch, withdraw
):
    from character_choices import evidence
    from character_follow_up import CharacterFollowUp, connection

    decisions, grant, read = sharing
    source = decisions.source()
    review = connection(tmp_path, "courier-turn-last", 21, source.draft)
    turn = review.get_review()["turn_ref"]
    get_review = review.get_review
    loaded = False

    def load():
        nonlocal loaded
        result = read()
        if withdraw == "launch":
            (tmp_path / "hand.toml").unlink()
        loaded = True
        return result

    def refresh():
        if loaded and withdraw == "marker":
            grant.unlink(missing_ok=True)
        return get_review()

    monkeypatch.setattr(review, "get_review", refresh)
    session = CharacterFollowUp(
        review,
        "turn",
        "last",
        source,
        decisions.source,
        evidence("last"),
        lambda: evidence("last"),
        replace(read, read=load),
    )
    assert session.read(review, turn, choice=True) == {"status": "unavailable"}
    assert loaded
    if withdraw == "marker":
        assert not grant.exists()
