import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path

import pytest

SCRIPT = str(Path("examples/model_chat.py").resolve())


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    root = tmp_path_factory.mktemp("saved")
    report = root / "review.json"
    digest = subprocess.check_output(
        [sys.executable, SCRIPT, "--prepare", str(report)], cwd=root, text=True
    ).strip()
    assert digest == sha256(report.read_bytes()).hexdigest()
    return report, digest


def test_same_chat_checks_an_independent_saved_comparison_then_returns_to_stop(saved):
    asyncio.run(check_chat(saved))


async def check_chat(saved):
    mcp = pytest.importorskip("mcp")
    report, digest = saved
    original = report.read_bytes()
    cmd = [sys.executable, SCRIPT, str(report), "--approve", digest]
    offline = json.loads(
        await asyncio.to_thread(subprocess.check_output, cmd, cwd=report.parent)
    )
    server = mcp.StdioServerParameters(
        command=sys.executable, args=cmd[1:] + ["--serve"], cwd=str(report.parent)
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()

        async def ask(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error
            assert json.loads(result.content[0].text) == result.structured_content
            return result.structured_content

        stop = await ask("answer_review")
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert tools["model_comparison"].annotations.read_only_hint
        args = {"turn_ref": stop["turn_ref"]}
        summary = await ask("model_comparison", **args)
        assert summary.pop("turn_ref") == stop["turn_ref"]
        assert summary == offline["summary"]
        assert summary["recommendation"] == "withheld"
        dev, val = summary["cohorts"]
        if find_spec("scipy") is None:
            assert dev["status"] == val["status"] == "analysis_unavailable"
            assert dev["effect"] is val["effect"] is None
        else:
            assert dev["effect"] < 0 < val["effect"] and val["status"] == "regression"
        assert (val["sources"], val["comparisons"]) == (2, 6)
        assert "control_loss" in val["failures"] and "untouched_loss" in val["failures"]
        assert summary["control"] == "mean"
        assert (summary["kept_lookahead"], summary["candidate_lookahead"]) == (0, 1)
        example = await ask("model_comparison", **args, view="validation")
        assert example.pop("turn_ref") == stop["turn_ref"]
        assert example == offline["validation"]
        rows = json.loads(original)["cohorts"][1]["rows"]
        assert example["perturbation"] == rows[1] and example["untouched"] == rows[0]
        for bad in ({"turn_ref": "old"}, args | {"file": "secret"}, args | {"action": "train"}):
            assert (await client.call_tool("model_comparison", bad)).is_error
        assert await ask("answer_review") == stop
    assert list(report.parent.iterdir()) == [report] and report.read_bytes() == original


def test_replacing_then_restoring_the_file_requires_new_approval(saved, tmp_path):
    asyncio.run(check_replacement(saved, tmp_path))


async def check_replacement(saved, tmp_path):
    mcp = pytest.importorskip("mcp")
    report, digest = saved
    copy = tmp_path / "review.json"
    copy.write_bytes(report.read_bytes())
    server = mcp.StdioServerParameters(
        command=sys.executable, args=[SCRIPT, str(copy), "--approve", digest, "--serve"]
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as client:
        await client.initialize()
        stop = (await client.call_tool("answer_review", {})).structured_content
        assert "model_comparison" in {t.name for t in (await client.list_tools()).tools}
        for changed in (report.read_bytes() + b" ", report.read_bytes()):
            copy.write_bytes(changed)
            assert "model_comparison" not in {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool("model_comparison", {"turn_ref": stop["turn_ref"]})
            assert result.is_error and set(result.structured_content) == {"status", "next_step"}
        assert (await client.call_tool("answer_review", {})).structured_content == stop


@pytest.fixture
def approved(saved, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    from kinelab.context import ReviewConnection
    from kinelab.model_answer import ApprovedModel, ModelGrant

    launch, binding, _ = sample(tmp_path / "session")
    connection = ReviewConnection(launch, measurements=binding)
    report, digest = saved
    pin = ModelGrant(
        "analyst",
        "movement",
        "stop",
        "timing-groups-v1",
        connection.get_review()["turn_ref"],
        digest,
        0,
    )
    return ApprovedModel(connection, pin, lambda: pin, lambda: 0, report.read_bytes)


def test_wrong_caller_scope_or_connection_cannot_open_content(approved):
    pin = approved.grant
    connection = approved.connection

    def unopened():
        pytest.fail("read before authorization")

    model = replace(approved, load=unopened)
    for field in ("caller", "project", "selection", "evidence_revision", "digest", "turn_ref"):
        changed = replace(pin, **{field: "other"})
        denied = replace(model, current=lambda grant=changed: grant)
        assert denied.read(connection, turn_ref=pin.turn_ref)["status"] == "unavailable"
        if field in ("project", "selection", "evidence_revision"):
            assert (
                replace(denied, grant=changed).read(connection, turn_ref=pin.turn_ref)["status"]
                == "unavailable"
            )
    assert model.read(object(), turn_ref=pin.turn_ref)["status"] == "unavailable"
    assert model.read(connection, turn_ref="old")["status"] == "unavailable"


def test_changed_content_or_loss_of_authority_during_final_read_discloses_nothing(approved):
    pin = approved.grant
    data = approved.load()

    def ask(model):
        return model.read(approved.connection, turn_ref=pin.turn_ref, view="validation")

    assert ask(approved)["status"] == "ready"

    def private_failure():
        raise RuntimeError("secret")

    for model in (
        replace(approved, revision=lambda: None),
        replace(approved, revision=lambda: False),
        replace(approved, revision=iter([0, 0, 2]).__next__),
        replace(approved, current=iter([pin, pin, None]).__next__),
        replace(approved, load=iter([data, data + b" "]).__next__),
        replace(approved, load=lambda: data + b" "),
        replace(approved, load=private_failure),
    ):
        result = ask(model)
        assert result["status"] == "unavailable" and set(result) == {"status", "next_step"}
        assert "secret" not in str(result)


def bind_report(approved, report):
    data = json.dumps(report).encode()
    pin = replace(approved.grant, digest=sha256(data).hexdigest())
    return replace(approved, grant=pin, current=lambda: pin, load=lambda: data)


def test_missing_validation_has_no_invented_example_or_effect(approved):
    report = json.loads(approved.load())
    report["cohorts"][1].update(
        sources=0,
        comparisons=0,
        rows=[],
        missing=["a", "b"],
        status="missing_source",
        effect=None,
    )
    model = bind_report(approved, report)
    summary = model.read(model.connection, turn_ref=model.grant.turn_ref)
    validation = summary["cohorts"][1]
    assert validation["effect"] is None and validation["missing"] == ["a", "b"]
    example = model.read(model.connection, turn_ref=model.grant.turn_ref, view="validation")
    assert example["perturbation"] is example["untouched"] is None


@pytest.mark.parametrize("value", [False, 0.0])
def test_live_revision_must_be_an_integer(approved, value):
    model = replace(approved, current=lambda: replace(approved.grant, epoch=value))
    assert (
        model.read(model.connection, turn_ref=model.grant.turn_ref)["status"] == "unavailable"
    )


@pytest.mark.parametrize(
    "defect", ["recommendation", "status", "failure", "interval", "missing", "empty"]
)
def test_digest_approval_does_not_make_malformed_results_displayable(approved, defect):
    report = json.loads(approved.load())
    validation = report["cohorts"][1]
    if defect == "recommendation":
        report["recommendation"] = "human_review"
    elif defect == "empty":
        validation["rows"] = []
    elif defect == "interval":
        validation["rows"][1]["authority"]["interval_id"] = "private detail"
    elif defect == "missing":
        validation.update(missing=["private detail"], status="missing_source", effect=None)
    elif defect == "status":
        validation["status"] = "private detail"
    else:
        validation["rows"][1]["failures"] = ["private detail"]
    model = bind_report(approved, report)
    for view in ("summary", "validation"):
        result = model.read(model.connection, turn_ref=model.grant.turn_ref, view=view)
        assert result["status"] == "unavailable" and "private detail" not in str(result)


def test_no_second_read_after_revocation(approved):
    reads = []

    def load():
        reads.append(True)
        return approved.load()

    model = replace(approved, load=load, revision=lambda: len(reads))
    assert (
        model.read(model.connection, turn_ref=model.grant.turn_ref)["status"] == "unavailable"
    )
    assert len(reads) == 1


@pytest.mark.parametrize("defect", ["control", "source"])
def test_comparison_must_agree_across_splits(approved, defect):
    report = json.loads(approved.load())
    if defect == "control":
        report["control"] = None
    else:
        development, validation = report["cohorts"]
        first = validation["rows"][0]["source"]
        for row in validation["rows"]:
            if row["source"] == first:
                row["source"] = development["rows"][0]["source"]
    model = bind_report(approved, report)
    assert (
        model.read(model.connection, turn_ref=model.grant.turn_ref)["status"] == "unavailable"
    )
