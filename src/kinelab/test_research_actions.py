import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
SCRIPT = str(Path("examples/study_chat.py").resolve())


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_one_read_only_connection_matches_offline_panel_and_citation(tmp_path):
    mcp = pytest.importorskip("mcp")
    offline = json.loads(
        await asyncio.to_thread(subprocess.check_output, [sys.executable, SCRIPT], cwd=tmp_path)
    )
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[SCRIPT, "--serve"], cwd=str(tmp_path)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        (tool,) = (await client.list_tools()).tools
        assert tool.name == "study_analysis" and tool.annotations.read_only_hint

        async def ask(args):
            result = await client.call_tool(tool.name, args)
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content
            return result.structured_content

        panel = await ask({})
        turn = panel.pop("turn_ref")
        assert panel == offline["panel"]
        assert panel["planned"]["sources"] == 6
        assert panel["planned"]["responses"] == 12
        assert panel["planned"]["effect"] == pytest.approx(2 / 3)
        assert panel["planned"]["interval_95"][1] == 1
        assert "independent sources" in panel["planned"]["uncertainty"]
        assert "vote" in panel["unsupported"]
        args = {"turn_ref": turn, "citation": panel["citation"]}
        cue = await ask(args)
        assert cue.pop("turn_ref") == turn and cue == offline["diagnostic"]
        assert cue["exploratory"]["unit"] == "cm"
        assert cue["exploratory"]["sample"] == 8
        assert "cannot establish cause" in cue["exploratory"]["limitation"]
        for bad in (args | {"turn_ref": "old"}, args | {"citation": "other"}, {"rater": "a"}):
            result = await client.call_tool(tool.name, bad)
            assert result.is_error and result.structured_content["code"] == "study_unavailable"
        assert (await client.call_tool("vote", {})).is_error
    assert not list(tmp_path.iterdir())


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(SCRIPT).parent))
    from study_chat import sample

    return sample(tmp_path)


def snapshot(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def follow(result):
    return {"turn_ref": result["turn_ref"], "citation": result["citation"]}


def test_stale_turn_and_no_private_rows_or_logs(panel, tmp_path, caplog):
    from kinelab.research_actions import StudySession

    original = snapshot(tmp_path)
    session = StudySession(panel)
    first = session.read({})
    args = follow(first)
    case = session.read(args)
    assert case["exploratory"]["detected_minus_missed"] == "-1/2"
    assert case["exploratory"]["value"] == "2"
    assert StudySession(panel).read(args)["status"] == "unavailable"
    assert session.read({})["turn_ref"] != args["turn_ref"]
    assert session.read(args)["status"] == "unavailable"
    rendered = json.dumps([first, case]) + caplog.text
    for row in panel.rows:
        assert (
            row.rater not in rendered
            and row.token not in rendered
            and row.label not in rendered
        )
    assert snapshot(tmp_path) == original


@pytest.mark.parametrize(
    "change",
    ["rater", "other", "absent", "plan", "export", "open", "revision", "fault", "other_study"],
)
def test_denied_panel_and_interval_withhold_every_field(panel, tmp_path, change, caplog):
    from kinelab.research_actions import StudySession

    access = ("analyst", panel.approved)
    revision = 0

    def authorize():
        if access == "error":
            raise RuntimeError("private-diagnostic")
        return access

    session = StudySession(replace(panel, authorize=authorize, revision=lambda: revision))
    args = follow(session.read({}))
    if change == "rater":
        access = ("rater", panel.approved)
    elif change == "other":
        access = ("analyst", replace(panel.approved, caller="different"))
    elif change == "absent":
        access = None
    elif change == "plan":
        session.review = replace(session.review, plan=replace(panel.plan, unit="mm"))
    elif change == "export":
        panel.analysis._path.write_bytes(b"changed")
    elif change == "open":
        panel.analysis._path.unlink()
    elif change == "revision":
        revision = None
    elif change == "fault":
        access = "error"
    else:
        other = replace(panel.approved, protocol="0" * 64)
        access = ("analyst", other)
    before = snapshot(tmp_path)
    for request in (args, {}):
        result = session.read(request)
        assert result["code"] == "study_unavailable"
        assert set(result) == {"status", "code", "next_step"}
    assert "private-diagnostic" not in caplog.text
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("interval", [False, True])
def test_withdrawal_during_last_read_cannot_return_cached_facts(panel, monkeypatch, interval):
    from kinelab.analysis import StudyAnalysis
    from kinelab.research_actions import StudySession

    epoch = 0
    session = StudySession(replace(panel, revision=lambda: epoch))
    args = follow(session.read({})) if interval else {}
    reopen = StudyAnalysis.reopen

    def withdraw(*args, **kwargs):
        nonlocal epoch
        result = reopen(*args, **kwargs)
        epoch += 2
        return result

    monkeypatch.setattr(StudyAnalysis, "reopen", withdraw)
    assert session.read(args)["status"] == "unavailable"
    assert epoch > 0


def test_analyst_cannot_be_a_panel_rater(panel):
    from kinelab.research_actions import StudySession

    pin = replace(panel.approved, caller=panel.rows[0].rater)
    session = StudySession(replace(panel, approved=pin, authorize=lambda: ("analyst", pin)))
    assert session.read({})["status"] == "unavailable"


def test_second_approved_export_cannot_inherit_a_turn(panel, tmp_path):
    from study_chat import sample

    from kinelab.research_actions import StudySession

    session = StudySession(panel)
    args = follow(session.read({}))
    other = tmp_path / "other"
    other.mkdir()
    session.review = sample(other)
    assert panel.plan.export != session.review.plan.export
    assert session.read(args)["status"] == "unavailable"


def test_late_role_withdrawal_at_revision_check_withholds_panel(panel):
    from kinelab.research_actions import StudySession

    role = "analyst"
    reads = 0

    def revision():
        nonlocal reads, role
        reads += 1
        if reads == 2:
            role = "rater"
        return 0

    review = replace(panel, revision=revision, authorize=lambda: (role, panel.approved))
    assert StudySession(review).read({})["status"] == "unavailable"


@pytest.mark.parametrize("failure", ["replacement", "outside_panel"])
def test_verified_panel_omits_an_unavailable_interval(panel, failure):
    from kinelab.research_actions import StudySession

    original = StudySession(panel).read({})
    if failure == "replacement":

        def changed(window):
            events = panel.load(window)
            newer = window.model_copy(update={"revision": "v2"})
            return events.model_copy(update={"window": newer})

        review = replace(panel, load=changed, revision=lambda: 2)
    else:
        pins = tuple(
            replace(pin, source="f" * 64) if pin.window == panel.approved.window else pin
            for pin in panel.plan.windows
        )
        plan = replace(panel.plan, windows=pins)
        approved = replace(panel.approved, cue=plan.fingerprint)
        review = replace(
            panel, plan=plan, approved=approved, authorize=lambda: ("analyst", approved)
        )
    session = StudySession(review)
    result = session.read({})
    assert result["planned"] == original["planned"]
    assert result["supported"] == ["closed_panel"]
    assert "cited_interval" in result["unsupported"]
    assert "citation" not in result and "turn_ref" not in result
    assert result["diagnostic"]["code"] == "cue_unavailable"
    assert session.read(follow(original))["status"] == "unavailable"
