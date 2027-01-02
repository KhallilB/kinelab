import json
import subprocess
import sys
from contextlib import asynccontextmanager
from importlib.util import find_spec

import pytest

sdk = pytest.mark.anyio if find_spec("mcp") else pytest.mark.skip(reason="Needs the MCP extra")
EXAMPLE = "examples/resume_review.py"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def terminal(*args, exit_code=0):
    result = subprocess.run(
        [sys.executable, EXAMPLE, *args],
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == exit_code, result.stderr
    return json.loads(result.stdout) if "--json" in args else result.stdout


@asynccontextmanager
async def client(case):
    import mcp

    server = mcp.StdioServerParameters(
        command=sys.executable, args=[EXAMPLE, "--serve", "--case", case]
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as session:
        await session.initialize()
        yield session


@sdk
@pytest.mark.parametrize("case", ["project", "policy", "denied", "unsupported", "stale"])
async def test_wrong_scope_never_falls_back_to_a_broader_review(case):
    refusal = terminal("--case", case, "--json", exit_code=2)
    assert refusal["status"] == "unavailable" and refusal["next_step"]
    assert set(refusal) == {"status", "code", "next_step"}
    async with client(case) as session:
        assert not (await session.list_tools()).tools
        for tool in ("overview", "get_review"):
            result = await session.call_tool(tool)
            assert result.is_error and result.structured_content == refusal


@sdk
@pytest.mark.parametrize("case", ["complete", "missing"])
async def test_fresh_turns_recover_one_exact_request_without_a_transcript(case):
    saved = terminal("--case", case, "--json")
    previous = None
    for _ in range(2):
        async with client(case) as session:
            tools = {t.name: t for t in (await session.list_tools()).tools}
            check = tools["inspect_check"].input_schema["properties"]["check_id"]
            assert check["enum"] == ["arrival"]
            review = (await session.call_tool("get_review")).structured_content
            turn = review.pop("turn_ref")
            assert review == saved["review"]
            assert review["checks"] == review["measurements"] == ["arrival"]
            args = {"turn_ref": turn, "check_id": "arrival"}
            if previous:
                assert turn != previous
                assert (
                    await session.call_tool("inspect_check", args | {"turn_ref": previous})
                ).is_error
            previous = turn
            for override in (
                {"check_id": "delay"},
                {"check_id": "coverage"},
                {"approve": True},
            ):
                refused = await session.call_tool("inspect_check", args | override)
                assert refused.is_error and "row" not in refused.structured_content
            facts = (await session.call_tool("inspect_check", args)).structured_content
            assert facts == saved["facts"] | {"turn_ref": turn}
            assert facts["row"]["unit"] == "min" and facts["scored_offset_seconds"] == "0"
            assert review["sample"] == 8 and "frame 8" in review["brief"]["clock"]
            assert facts["row"]["candidate"] == (None if case == "missing" else 2)
            reply = await session.call_tool("prepare_reply", args | {"advice": "Check source."})
            assert reply.structured_content["facts"] == facts
            assert reply.structured_content["cause"] == "unknown"


def test_edit_starts_another_request_without_rewriting_history():
    original = terminal("--history", "--json")
    edited = terminal("--question", "Did arrival change?", "--json")
    assert edited["request_id"] != original["request_id"]
    assert edited["question"] == "Did arrival change?"
    assert edited["agent_check"] == original["agent_check"]
    assert original["actions"] == [] and original["recording_revision"] == "unknown"
    assert original["blocker"] and original["human_follow_up"]
    text = terminal("--history")
    for field in ("request_id", "question", "agent_check", "blocker", "clock", "role"):
        assert original[field] in text
    assert "turn_ref" not in text and "facts" not in original


@pytest.mark.parametrize("change", ["role", "question", "units", "preference", "exception"])
def test_current_caller_must_match_the_approved_request(tmp_path, monkeypatch, change):
    from dataclasses import replace
    from runpy import run_path

    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    sample = run_path(EXAMPLE)["sample"]
    launch, options = sample(tmp_path / "sample", "complete")
    resume = options["resume"]
    grant = resume.authorize()

    def authorize():
        if grant is None:
            raise RuntimeError("private")
        return grant

    options["resume"] = replace(resume, authorize=authorize)
    if change in {"units", "preference"}:
        inputs = options["measurements"].inputs
        field = {"minutes": False} if change == "units" else {"preferred": "lower"}
        inputs["measures"] = tuple(
            m.model_copy(update=field) if m.metric_id == "arrival" else m
            for m in inputs["measures"]
        )
    connection = ReviewConnection(launch, **options)
    if change in {"role", "question", "exception"}:
        turn = connection.get_review()["turn_ref"]
        grant = (
            ("visitor", resume.request)
            if change == "role"
            else ("reviewer", replace(resume.request, question="Something else?"))
        )
        if change == "exception":
            grant = None
        denied = connection.prepare_reply(turn_ref=turn, check_id="arrival", advice="Try again")
        assert "facts" not in denied
        grant = resume.authorize()
    assert connection.get_review()["status"] == "unavailable"


def test_missing_brief_identifies_recovery_without_disclosing_values():
    args = ("--case", "missing")
    live = terminal(*args, "--json")["review"]["brief"]
    history = terminal(*args, "--history", "--json")
    preview = terminal(*args, "--question", "Can we compare arrival?", "--json")
    assert "candidate arrival" in live["blocker"].lower() and "missing" in live["blocker"]
    assert live["human_follow_up"].startswith("Restore")
    assert history == live | {"actions": []}
    for brief in (history, preview):
        assert brief["blocker"] == live["blocker"]
        assert brief["human_follow_up"] == live["human_follow_up"]
        assert not {"facts", "row", "baseline", "candidate", "delta"} & brief.keys()
    text = terminal(*args, "--history")
    assert live["blocker"] in text and live["human_follow_up"] in text
    assert "3 min" not in text


@pytest.fixture
def scoped_review(tmp_path, monkeypatch):
    from dataclasses import replace
    from hashlib import sha256
    from runpy import run_path

    from kinelab.context import ReviewConnection

    monkeypatch.syspath_prepend("examples")
    launch, options = run_path(EXAMPLE)["sample"](tmp_path / "sample", "complete")
    hidden = """[[reviews]]
id = "other"
label = "Hidden"
capability = "coverage"
latest = "absent"
evidence = []

"""
    data = launch.read_text().replace('["stop"]', '["other", "stop"]')
    data = data.replace("[[reviews]]", hidden + "[[reviews]]").replace("arrival", "departure")
    launch.write_text(data)
    request = replace(
        options["resume"].request,
        check_id="departure",
        preferred="lower",
        question="Did departure change?",
        launch_sha256=sha256(data.encode()).hexdigest(),
    )
    return ReviewConnection(
        launch,
        resume=replace(
            options["resume"], request=request, authorize=lambda: ("reviewer", request)
        ),
        measurements=replace(options["measurements"], launch=data.encode()),
    )


def test_hidden_reviews_do_not_count_toward_resumed_offsets(scoped_review):
    assert [r["id"] for r in scoped_review.overview()["reviews"]] == ["stop"]
    for status in (None, "ready"):
        assert scoped_review.overview(status=status, offset=1)["reviews"] == []


def test_resumed_unchanged_row_does_not_report_hidden_changes(scoped_review):
    turn = scoped_review.get_review()["turn_ref"]
    args = {"turn_ref": turn, "check_id": "departure"}
    facts = scoped_review.inspect_check(**args)
    assert facts["row"]["change"] == "unchanged" and facts["row"]["delta"] == 0
    assert facts["code"] == "unchanged"
    assert facts["next_step"] == "Review the planned intervals."
    assert scoped_review.prepare_reply(**args, advice="Check source.")["facts"] == facts


def test_resuming_one_measurement_excludes_even_a_matching_job(scoped_review):
    from unittest.mock import Mock

    from kinelab.job_status import JobReview, can_read_job, job_status

    job = JobReview(
        scoped_review._path.read_bytes(),
        Mock(),
        Mock(fingerprint="approved"),
        scoped_review._path.parent,
        "same",
        Mock(return_value=True),
        Mock(),
    )
    job.service._selection.return_value = scoped_review._initial.binding
    assert scoped_review.get_review()["status"] == "ready"
    assert not can_read_job(scoped_review, job)
    assert job_status(scoped_review, job)["status"] == "unavailable"
    job.is_approved.assert_not_called()
