import json
from decimal import Decimal, Inexact, localcontext
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

from kinelab.citations import Claim, ClaimManifest, ReplayLinks, check_claims, check_replay
from kinelab.receipt import parse_receipt
from kinelab.snapshot import capture
from kinelab.summary import comparison_summary

DEMO = Path(__file__).parents[1] / "examples" / "verified-run"
PIN = "4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864"


def cell(**changes):
    values = {
        "target": "table.1",
        "window": "stop",
        "metric": "drift",
        "unit": "mm",
        "cohort": "demo",
        "places": 0,
        "value": Decimal(3),
    }
    return Claim(**(values | changes))


def manifest(*claims, receipt="receipt.json", output_id="result"):
    return ClaimManifest(receipt=receipt, output_id=output_id, claims=claims)


@pytest.mark.parametrize(
    ("field", "wrong", "expected"),
    [("value", Decimal(4), Decimal(3)), ("unit", "cm", "mm"), ("cohort", "train", "demo")],
)
def test_points_to_stale_cell_and_expected_source(field, wrong, expected):
    report = manifest(cell(target="figure.1"), cell(**{field: wrong}))
    result = check_claims(report, DEMO, approved_project="movement", receipt_sha256=PIN)
    assert result.status == "blocked"
    (mismatch,) = result.mismatches
    assert (mismatch.target, mismatch.field, mismatch.expected) == ("table.1", field, expected)
    assert (mismatch.run_id, mismatch.output_id, mismatch.window) == (
        "stop-01",
        "result",
        "stop",
    )


def test_caps_disclosed_mismatches():
    report = manifest(*(cell(target=f"table.{i}", unit="cm") for i in range(25)))
    result = check_claims(report, DEMO, approved_project="movement", receipt_sha256=PIN)
    assert len(result.mismatches) == 20 and result.truncated


@pytest.mark.parametrize("change", ["missing", "changed", "receipt"])
def test_damaged_source_preserves_figure_and_receipt(tmp_path, change):
    root = copytree(DEMO, tmp_path / "run")
    figure = root / "figure.svg"
    figure.write_bytes(b"last good figure")
    source = root / "result.csv"
    receipt = root / "receipt.json"
    if change == "missing":
        source.unlink()
    elif change == "changed":
        source.write_text("window,drift_mm\nstop,4\n")
    else:
        receipt.write_bytes(receipt.read_bytes() + b" ")
    before = receipt.read_bytes()
    result = check_claims(
        manifest(cell(target="figure.svg")),
        root,
        approved_project="movement",
        receipt_sha256=PIN,
    )
    assert result.status == "blocked"
    assert figure.read_bytes() == b"last good figure"
    assert receipt.read_bytes() == before


@pytest.mark.parametrize(
    ("row", "status"),
    [
        ("stop,3.25", "verified"),
        ("stop,3.26", "blocked"),
        ("stop,NaN", "blocked"),
        ("stop,3._2", "blocked"),
        ("walk,3.2", "blocked"),
        ("stop,3.2\nstop,3.2", "blocked"),
    ],
)
def test_rounds_one_unambiguous_planned_value_half_even(tmp_path, row, status):
    root = copytree(DEMO, tmp_path / "run")
    (root / "result.csv").write_text(f"window,drift_mm\n{row}\n")
    record = json.loads((root / "receipt.json").read_bytes())
    record["outputs"][0].update(capture(root, "result.csv").model_dump())
    raw = json.dumps(record).encode()
    (root / "receipt.json").write_bytes(raw)
    with localcontext() as context:
        context.traps[Inexact] = True
        result = check_claims(
            manifest(cell(value=Decimal("3.2"), places=1)),
            root,
            approved_project="movement",
            receipt_sha256=sha256(raw).hexdigest(),
        )
    assert result.status == status


@pytest.mark.parametrize("name", ["receipt.json", "candidate.json"])
def test_each_passing_run_needs_its_own_replay_links(tmp_path, name):
    root = copytree(DEMO, tmp_path / "run")
    catalog = root / "comparisons.toml"
    original = catalog.read_text()
    reverse = original.split("[comparisons.partial]")[0].split("\n", 1)[1]
    reverse = reverse.replace("comparisons.stop", "comparisons.reverse")
    reverse = (
        reverse.replace(".baseline", ".other")
        .replace(".candidate", ".baseline")
        .replace(".other", ".candidate")
    )
    catalog.write_text(original + reverse)
    assert comparison_summary(catalog, "stop").status == "matched"
    assert comparison_summary(catalog, "reverse").status == "matched"
    raw = (root / name).read_bytes()
    run = parse_receipt(raw)
    report = manifest(cell(), receipt=name, output_id=run.outputs[0].id)
    links = {
        "run_id": run.run_id,
        "receipt_sha256": sha256(raw).hexdigest(),
        "code_sha256": run.code.sha256,
        "evaluator_sha256": run.evaluator.sha256,
        "output_sha256": run.outputs[0].sha256,
    }

    def check(**ids):
        return check_replay(
            report,
            root,
            approved_project="movement",
            receipt_sha256=links["receipt_sha256"],
            replay=ReplayLinks(**ids),
        )

    missing = check()
    assert missing.status == "blocked" and set(missing.links) == set(links)
    for field in links:
        wrong = check(**(links | {field: "0" * 64}))
        assert wrong.status == "blocked" and wrong.links == (field,)
    assert check(**links).status == "verified"
    assert (root / name).read_bytes() == raw


@pytest.mark.parametrize(
    "token", ["3.0000000000000001", "2.9999999999999999", "3", '"3._0"', '" 3 "', '"３"']
)
def test_json_requires_exact_decimal_strings(token):
    raw = manifest(cell(places=18)).model_dump_json().replace('"3"', token)
    with pytest.raises(ValueError):
        ClaimManifest.model_validate_json(raw)


def test_json_preserves_last_decimal_place():
    report = manifest(cell(places=18, value=Decimal("3.0000000000000001")))
    restored = ClaimManifest.model_validate_json(report.model_dump_json())
    result = check_claims(restored, DEMO, approved_project="movement", receipt_sha256=PIN)
    assert result.status == "blocked" and result.mismatches[0].field == "value"


def test_duplicate_targets_are_ambiguous():
    with pytest.raises(ValueError):
        manifest(cell(), cell(value=Decimal(4)))


def test_staged_copy_cannot_stand_in_for_published_receipt(tmp_path):
    root = copytree(DEMO, tmp_path / "run")
    staging = root / ".Staging-test"
    staging.mkdir()
    (root / "receipt.json").rename(staging / "receipt.json")
    report = manifest(cell(), receipt=".Staging-test/receipt.json")
    args = {"approved_project": "movement", "receipt_sha256": PIN}
    assert check_claims(report, root, **args).code == "invalid_receipt"
    assert check_replay(report, root, **args, replay=ReplayLinks()).code == "invalid_receipt"


def test_unvalidated_copy_cannot_verify_a_float():
    report = manifest(cell()).model_copy(
        update={"claims": (cell().model_copy(update={"value": 3.0}),)}
    )
    result = check_claims(report, DEMO, approved_project="movement", receipt_sha256=PIN)
    assert result.status == "blocked"


def test_later_claim_value_cannot_hide_a_conflicting_number():
    raw = manifest(cell()).model_dump_json().replace('"value":"3"', '"value":"4","value":"3"')
    with pytest.raises(ValueError, match="duplicate_field"):
        ClaimManifest.model_validate_json(raw)


def test_later_replay_id_cannot_redirect_attribution():
    with pytest.raises(ValueError, match="duplicate_field"):
        ReplayLinks.model_validate_json(b'{"run_id":"stop-02","run_id":"stop-01"}')


def test_sample_identifies_the_outdated_value():
    data = (DEMO.parent / "claims.json").read_bytes()
    report = ClaimManifest.model_validate_json(data)
    result = check_claims(report, DEMO, approved_project="movement", receipt_sha256=PIN)
    (issue,) = result.mismatches
    assert (issue.target, issue.field, issue.expected) == ("table.1", "value", Decimal(3))
