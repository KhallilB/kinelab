import json
import platform
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

from kinelab.citations import Claim, ClaimManifest, check_claims
from kinelab.context import ReviewConnection
from kinelab.decision_record import DecisionHistory, SharedDecision
from kinelab.figures import FigurePlan, rebuild_figure
from kinelab.snapshot import capture

EXAMPLES = Path("examples").resolve()
PLOT = EXAMPLES / "plot_figure.py"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200"><text x="10" y="20">drift (mm)</text><path d="M30 30V160H390" fill="none" stroke="black"/><circle cx="100" cy="128" r="4"/><text x="100" y="176">stop</text><circle cx="200" cy="114" r="4"/><text x="200" y="176">turn</text><text x="320" y="194">window</text></svg>'


@pytest.fixture
def approved(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES))
    from share_decision import facts, sample

    launch, options = sample(tmp_path / "sample", "complete")
    binding = options["measurements"]
    connection = ReviewConnection(launch, measurements=binding)
    root = copytree(EXAMPLES / "verified-run", tmp_path / "scorecard")
    receipt = json.loads((root / "receipt.json").read_bytes())
    for name in ("plan", "inventory"):
        path = root / receipt[name]["path"]
        path.write_text(path.read_text().replace('["stop"]', '["stop","turn"]'))
        receipt[name].update(capture(root, path.name).model_dump())
    (root / "result.csv").write_text("window,drift_mm\nstop,3.25\nturn,4.55\n")
    receipt["outputs"][0].update(capture(root, "result.csv").model_dump())
    (root / "receipt.json").write_text(json.dumps(receipt))
    digest = capture(root, "receipt.json").sha256
    manifest = ClaimManifest(
        receipt="receipt.json",
        output_id="result",
        claims=tuple(
            Claim(
                target=f"plot.{window}",
                window=window,
                metric="drift",
                unit="mm",
                cohort="demo",
                places=1,
                value=value,
            )
            for window, value in (("stop", "3.2"), ("turn", "4.6"))
        ),
    )
    grant = replace(
        facts(binding.inputs),
        scorecard_receipt=digest,
        scorecard=check_claims(
            manifest, root, approved_project="movement", receipt_sha256=digest
        ),
    )
    history = DecisionHistory(tmp_path, lambda: grant)
    draft = history.draft(connection, reason="Required event changed.")
    ref = history.save(connection, draft, choice="reject")
    history.share(connection, ref)
    plan = FigurePlan(
        decision_ref=ref,
        receipt_sha256=digest,
        manifest=manifest,
        python_version=platform.python_version(),
        plotter_sha256=sha256(PLOT.read_bytes()).hexdigest(),
        artifact_sha256=sha256(SVG).hexdigest(),
    )
    return plan, {
        "root": root,
        "connection": connection,
        "decision": SharedDecision(history, ref),
        "plotter": PLOT,
        "approved_sha256": plan.fingerprint,
    }


def test_rebuild_from_saved_decision_preserves_exact_rounded_points(approved):
    plan, options = approved
    result = rebuild_figure(FigurePlan.model_validate_json(plan.model_dump_json()), **options)
    assert result.status == "verified"
    assert result.svg == SVG and result.artifact_sha256 == plan.artifact_sha256
    assert result.series.points == plan.manifest.claims
    assert (result.series.x_axis, result.series.y_axis, result.series.unit) == (
        "window",
        "drift",
        "mm",
    )
    assert result.series.transform == "half-even"
    assert result.plan == plan
    assert not result.differences


@pytest.mark.parametrize(
    "field,value,expected", [("value", "3.3", "3.2"), ("unit", "cm", "mm")]
)
def test_changed_plotter_output_identifies_point_without_touching_report(
    tmp_path, approved, field, value, expected
):
    plan, options = approved
    report = tmp_path / "report.md"
    report.write_bytes(b"Approved report")
    figure = tmp_path / "figure.svg"
    figure.write_bytes(SVG)
    changed = tmp_path / "changed.py"
    changed.write_text(
        PLOT.read_text()
        + f"""
data=json.loads(Path('series.json').read_bytes())
data['points'][0]['{field}']='{value}'
Path('series.json').write_text(json.dumps(data))
"""
    )
    plan = plan.model_copy(update={"plotter_sha256": sha256(changed.read_bytes()).hexdigest()})
    options.update(plotter=changed, approved_sha256=plan.fingerprint)
    result = rebuild_figure(plan, **options)
    assert result.status == "blocked" and result.svg is None
    diff = result.differences[0]
    assert (diff.target, diff.field, diff.expected, diff.actual) == (
        "plot.stop",
        field,
        expected,
        value,
    )
    assert report.read_bytes() == b"Approved report" and figure.read_bytes() == SVG
    assert not (tmp_path / "series.json").exists()


@pytest.mark.parametrize(
    "field,value,expected", [("unit", "cm", "mm"), ("value", "8.9", "4.6")]
)
def test_stale_claim_is_compared_to_receipt_before_plotting(approved, field, value, expected):
    plan, options = approved
    raw = json.loads(plan.model_dump_json())
    raw["manifest"]["claims"][1][field] = value
    plan = FigurePlan.model_validate_json(json.dumps(raw))
    options.update(approved_sha256=plan.fingerprint, plotter=Path("missing.py"))
    result = rebuild_figure(plan, **options)
    assert result.code == "claim_mismatch" and result.svg is None
    diff = result.differences[0]
    assert (diff.target, diff.field, diff.expected, diff.actual) == (
        "plot.turn",
        field,
        expected,
        value,
    )


@pytest.mark.parametrize(
    "change,code",
    [
        ("plotter", "plotter_changed"),
        ("grant", "decision_unavailable"),
        ("receipt", "receipt_mismatch"),
        ("approval", "plan_changed"),
        ("artifact", "figure_mismatch"),
    ],
)
def test_cannot_substitute_evidence_or_command(tmp_path, approved, change, code):
    plan, options = approved
    if change == "plotter":
        path = tmp_path / "different.py"
        path.write_bytes(PLOT.read_bytes() + b"\n")
        options["plotter"] = path
    elif change == "grant":
        (tmp_path / f"{plan.decision_ref}.shared").unlink()
    elif change == "approval":
        options["approved_sha256"] = "0" * 64
    else:
        plan = plan.model_copy(update={change + "_sha256": "a" * 64})
        options["approved_sha256"] = plan.fingerprint
    result = rebuild_figure(plan, **options)
    assert result.status == "blocked" and result.code == code and result.svg is None


@pytest.mark.parametrize("stage", [1, 2])
def test_revocation_during_rebuild_withholds_result(tmp_path, approved, monkeypatch, stage):
    from kinelab import figures

    plan, options = approved
    check = figures.check_claims
    calls = 0

    def revoke(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = check(*args, **kwargs)
        if calls == stage:
            (tmp_path / f"{plan.decision_ref}.shared").unlink()
        return result

    monkeypatch.setattr(figures, "check_claims", revoke)
    result = rebuild_figure(plan, **options)
    assert result.code == "decision_unavailable"
    assert result.plan is result.svg is result.series is None
