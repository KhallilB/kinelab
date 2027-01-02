import asyncio
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).parents[1] / "examples"


def keyboard(
    *args,
    script=EXAMPLES / "review_incidents.py",
    commands="first\nnext\nfilter speed\nclear\nnext\nprevious\nseek\nquit\n",
):
    return subprocess.run(
        [sys.executable, script, *args],
        input=commands,
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout


def test_keyboard_preserves_position_and_only_seeks_on_request():
    rows = [json.loads(line) for line in keyboard("--json").splitlines()]
    first, second, hidden, restored, third, back, seek = rows
    assert [r["incident"]["source_tick"] for r in (first, second, third)] == [8, 10, 11]
    assert first["incident"]["before"] == "1"
    assert second["incident"]["before"] is None
    assert third["incident"]["after"] == "6"
    assert second == restored == back
    assert hidden["total"] == 3 and hidden["visible"] == 0
    assert hidden["metric"] == "speed" and hidden["incident"] is None
    assert hidden["missing"] == 1 and hidden["first_gap"] == 9
    assert hidden["event_ref"] == second["event_ref"]
    assert all(r["playback_tick"] == 7 for r in rows[:-1])
    assert seek["playback_tick"] == 10
    text = keyboard()
    assert "unknown" in text and "Clear" in text and "Missing" in text and "0 of 3" in text
    assert max(map(len, text.splitlines())) <= 40


def test_chat_matches_keyboard_then_stops_on_mutation_and_revocation(tmp_path):
    mcp = pytest.importorskip("mcp")
    root = shutil.copytree(EXAMPLES / "verified-run", tmp_path / "verified-run")
    script = shutil.copy(EXAMPLES / "review_incidents.py", tmp_path)
    server = mcp.StdioServerParameters(command=sys.executable, args=[str(script), "--serve"])

    def recovery(reply):
        result = reply.structured_content
        assert set(result) == {"status", "next_step"}
        message = keyboard(script=script, commands="first\n")
        assert result["next_step"] in " ".join(message.split())
        assert max(map(len, message.splitlines())) <= 40
        assert str(root) not in reply.model_dump_json() + message

    async def chat():
        async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
            await client.initialize()
            assert "review_incident" in [t.name for t in (await client.list_tools()).tools]
            turn = (await client.call_tool("get_review")).structured_content["turn_ref"]
            args = {"turn_ref": turn, "direction": "first"}
            bad = await client.call_tool("review_incident", args | {"turn_ref": "foreign"})
            assert bad.is_error
            directions = ("first", "next", "current", "current", "next", "previous")
            for i, direction in enumerate(directions):
                args["direction"] = direction
                query = args | {"metric": "speed"} if i == 2 else args
                reply = await client.call_tool("review_incident", query)
                assert not reply.is_error
                assert reply.structured_content == expected[i]
                args["event_ref"] = reply.structured_content["event_ref"]
            (root / "motion.csv").write_text("changed")
            stale = await client.call_tool("review_incident", args)
            assert stale.is_error and stale.structured_content["status"] == "stale"
            recovery(stale)
            (root / "runs.toml").unlink()
            denied = await client.call_tool("review_incident", args)
            assert denied.is_error and denied.structured_content["status"] == "denied"
            recovery(denied)
            assert "review_incident" not in [t.name for t in (await client.list_tools()).tools]

    expected = [json.loads(line) for line in keyboard("--json").splitlines()]
    for row in expected:
        del row["playback_tick"]
    asyncio.run(chat())


def test_stale_coverage_cannot_load_diagnostics(tmp_path):
    from kinelab.context import ReviewConnection
    from kinelab.event_list import WindowRef
    from kinelab.review_queue import IncidentReview, review_incident

    root = shutil.copytree(EXAMPLES / "verified-run", tmp_path / "verified-run")
    launch = root / "runs.toml"
    connection = ReviewConnection(launch)
    source = IncidentReview(
        launch.read_bytes(),
        WindowRef(
            project="movement", recording_id="demo", revision="partial", interval_id="stop"
        ),
        "0" * 64,
        lambda _: True,
        lambda _: pytest.fail("read diagnostics"),
    )
    turn = connection.get_review()["turn_ref"]
    (root / "motion.csv").write_text("changed")
    assert (
        review_incident(connection, source, turn_ref=turn, direction="first")["status"]
        == "stale"
    )


@pytest.fixture
def sample():
    return runpy.run_path(str(EXAMPLES / "review_incidents.py"))["sample"]


def incidents(*samples, metric=None, after=None):
    from hashlib import sha256

    from kinelab.context import ReviewConnection
    from kinelab.event_list import EventList, WindowRef
    from kinelab.observed_motion import Timebase
    from kinelab.review_queue import IncidentReview, review_incident

    launch = EXAMPLES / "verified-run" / "runs.toml"
    connection = ReviewConnection(launch)
    events = EventList(
        window=WindowRef(
            project="movement", recording_id="demo", revision="partial", interval_id="stop"
        ),
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=samples,
    )
    source = IncidentReview(
        launch.read_bytes(),
        events.window,
        sha256(events.model_dump_json().encode()).hexdigest(),
        lambda _: True,
        lambda _: events,
    )
    return review_incident(
        connection,
        source,
        turn_ref=connection.get_review()["turn_ref"],
        direction="next" if after else "first",
        event_ref=after,
        metric=metric,
    )


@pytest.mark.parametrize("end", [10, 10**12])
def test_missing_display_indices_break_the_previous_measurement(sample, end):
    result = incidents(sample(8, 1), sample(end, 4))
    assert result["missing"] == end - 9 and result["first_gap"] == 9
    assert result["incident"]["before"] is None


def test_unknown_diagnostics_are_distinct_from_observed_passing(sample):
    passed = sample(8, 1)
    empty = passed.model_copy(update={"actions": ()})
    assert incidents()["support"] == "unknown"
    assert incidents(empty)["support"] == "unknown"
    filtered = incidents(passed, metric="speed")
    assert filtered["support"] == "unknown" and filtered["clear_filter"]
    assert incidents(passed)["support"] == "observed"
    assert incidents(passed, sample(9, None))["support"] == "partial"


def test_simultaneous_violations_keep_values_but_no_ambiguous_prior(sample):
    first = sample(8, 4)
    other = sample(8, 7).actions[0].model_copy(update={"event_id": "other"})
    samples = (first.model_copy(update={"actions": (*first.actions, other)}), sample(9, 5))
    one = incidents(*samples)
    assert one["status"] == "ready"
    two = incidents(*samples, after=one["event_ref"])
    three = incidents(*samples, after=two["event_ref"])
    assert [r["incident"]["after"] for r in (one, two, three)] == ["4", "7", "5"]
    assert three["incident"]["before"] is None
