import json
import runpy
from pathlib import Path
from shutil import copytree

import pytest


@pytest.fixture
def sample(tmp_path):
    examples = Path(__file__).parents[2] / "examples"
    copied = copytree(examples / "csv-preview", tmp_path / "csv-preview")
    demo = runpy.run_path(str(examples / "import_sample.py"))
    return demo["import_action"](copied, tmp_path), demo["render"], copied


def test_correct_one_field_and_reopen_same_receipt(sample):
    evaluate, render, source = sample
    fields = {"column": "distance", "unit": ""}
    invalid = evaluate(fields, None)
    html = render(token="safe", fields=fields, result=invalid, saved=None)
    assert 'href="#unit"' in html and 'aria-invalid="true"' in html
    assert 'value="distance" selected' in html
    assert evaluate(dict(fields, unit="m"), None)["status"] == "invalid"
    fields["unit"] = "cm"
    preview = evaluate(fields, None)
    assert not list(source.parent.glob(".imports-*"))
    token = preview["preview_sha256"]
    assert evaluate(fields, token)["code"] == "import_saved"
    assert evaluate(fields, token)["code"] == "already_saved"
    (receipt,) = source.parent.glob(".imports-study/*.json")
    assert receipt.stem == token and json.loads(receipt.read_bytes())["split"] == "demo"


def test_change_after_preview_stops_confirmation(sample):
    evaluate, _, source = sample
    fields = {"column": "distance", "unit": "cm"}
    token = evaluate(fields, None)["preview_sha256"]
    (source / "distance.csv").write_bytes(b"new data")
    assert evaluate(fields, token)["status"] == "invalid"
    assert not list(source.parent.glob(".imports-*"))


def test_confirmation_rechecks_the_link_without_replacing_it(sample, monkeypatch):
    from kinelab import publication

    def fail(_):
        raise OSError

    evaluate, render, source = sample
    fields = {"column": "distance", "unit": "cm"}
    token = evaluate(fields, None)["preview_sha256"]
    monkeypatch.setattr(publication, "_sync_directory", fail)
    uncertain = evaluate(fields, token)
    assert uncertain["code"] == "publication_unconfirmed"
    html = render(token="safe", fields=fields, result=uncertain, saved=None)
    assert 'value="check"' in html and "Check saved import" in html and token in html
    assert evaluate(fields, token, reconcile=True)["code"] == "already_saved"
    (receipt,) = source.parent.glob(".imports-study/*.json")
    receipt.write_bytes(b"other")
    assert evaluate(fields, token, reconcile=True)["code"] == "import_conflict"
    assert receipt.read_bytes() == b"other"
    receipt.rename(source / "moved")
    assert evaluate(fields, token, reconcile=True)["status"] == "invalid"
    assert not receipt.exists()
