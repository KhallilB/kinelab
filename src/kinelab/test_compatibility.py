import json
import os
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.compatibility import CompatibilityError, RecordPin
from kinelab.receipt import parse_receipt, resolve_receipt

FROZEN = Path("examples/verified-run")
BASE = RecordPin(
    project="movement",
    receipt="receipt.json",
    sha256="4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864",
)
ALTERNATE = RecordPin(
    project="movement",
    receipt="alternate.json",
    sha256="87d5cfe11c1684d79e4820d6761b9e43e615851d1d37078e9d99df4168253128",
)


def files(root):
    return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}


@pytest.mark.parametrize("pin,window", [(BASE, "stop"), (ALTERNATE, "turn")])
def test_frozen_original_matches_public_reader_without_rewriting_coverage(pin, window):
    before = files(FROZEN)
    expected = parse_receipt(before[pin.receipt])
    result = pin.verify(FROZEN)
    assert result.sha256 == pin.sha256 == sha256(before[pin.receipt]).hexdigest()
    assert result.receipt == expected
    assert (result.plan, result.inventory) == resolve_receipt(
        expected, FROZEN, approved_project="movement"
    )
    assert result.plan.windows == {"stop"}
    assert result.inventory.windows == {window}
    assert files(FROZEN) == before


def test_interrupted_rebuild_leaves_previous_view_and_legacy_reader_usable(
    tmp_path, monkeypatch
):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    before = files(root)
    old, new = tmp_path / "previous", tmp_path / "upgrade"
    previous = BASE.rebuild(root, old)
    saved = previous.read_bytes()

    def interrupt(staged, destination):
        assert staged.read_bytes() == saved
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", interrupt)
        with pytest.raises(CompatibilityError, match="view_unavailable") as error:
            BASE.rebuild(root, new)
    assert "original" in error.value.next_step
    assert not files(new)
    assert BASE.verify(root, store=old) == BASE.verify(root)
    view = BASE.rebuild(root, new)
    assert BASE.verify(root, store=new) == BASE.verify(root, store=old)
    assert BASE.rebuild(root, new) == view
    assert previous.read_bytes() == view.read_bytes() == saved
    assert files(root) == before


def test_future_receipt_is_not_guessed_or_converted(tmp_path):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    path = root / BASE.receipt
    future = path.read_bytes().replace(b"run-receipt-v1", b"run-receipt-v99")
    path.write_bytes(future)
    pin = BASE.model_copy(update={"sha256": sha256(future).hexdigest()})
    with pytest.raises(CompatibilityError, match="unsupported_receipt") as error:
        pin.rebuild(root, tmp_path / "views")
    assert "reader" in error.value.next_step
    assert not (tmp_path / "views").exists() and path.read_bytes() == future


@pytest.mark.parametrize(
    "update,code",
    [
        ({"schema": "receipt-view-v99"}, "unsupported_view"),
        ({"run_id": "other"}, "view_mismatch"),
    ],
)
def test_rebuild_never_overwrites_newer_or_conflicting_views(tmp_path, update, code):
    path = BASE.rebuild(FROZEN, tmp_path)
    changed = json.dumps(json.loads(path.read_bytes()) | update).encode()
    path.write_bytes(changed)
    with pytest.raises(CompatibilityError, match=code):
        BASE.verify(FROZEN, store=tmp_path)
    with pytest.raises(CompatibilityError, match=code):
        BASE.rebuild(FROZEN, tmp_path)
    assert path.read_bytes() == changed
    assert BASE.verify(FROZEN).receipt.run_id == "stop-01"


def test_projection_does_not_replace_verification_of_originals(tmp_path):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    store = tmp_path / "view"
    BASE.rebuild(root, store)
    (root / "result.csv").write_bytes(b"changed")
    with pytest.raises(CompatibilityError, match="invalid_evidence"):
        BASE.verify(root, store=store)


def test_equivalent_json_cannot_substitute_for_the_original_bytes(tmp_path):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    receipt = root / BASE.receipt
    receipt.write_bytes(receipt.read_bytes() + b"\n")
    with pytest.raises(CompatibilityError, match="receipt_digest_mismatch"):
        BASE.rebuild(root, tmp_path / "view")


def test_cannot_publish_a_view_inside_the_original_tree(tmp_path):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    before = files(root)
    with pytest.raises(CompatibilityError, match="separate_store_required"):
        BASE.rebuild(root, root)
    assert files(root) == before


def test_interruption_after_link_can_reopen_and_retry(tmp_path, monkeypatch):
    from kinelab import publication

    def interrupt(directory):
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(publication, "_sync_directory", interrupt)
        with pytest.raises(CompatibilityError, match="view_unavailable"):
            BASE.rebuild(FROZEN, tmp_path)
    assert BASE.verify(FROZEN, store=tmp_path) == BASE.verify(FROZEN)
    previous = files(tmp_path)
    BASE.rebuild(FROZEN, tmp_path)
    assert files(tmp_path) == previous


def test_duplicate_schema_is_never_assumed_to_be_the_supported_version(tmp_path):
    path = BASE.rebuild(FROZEN, tmp_path)
    path.write_bytes(b'{"schema":"receipt-view-v99",' + path.read_bytes()[1:])
    with pytest.raises(CompatibilityError, match="invalid_view"):
        BASE.verify(FROZEN, store=tmp_path)


def test_case_alias_cannot_put_a_view_inside_evidence(tmp_path):
    root = shutil.copytree(FROZEN, tmp_path / "original")
    alias = tmp_path / "ORIGINAL"
    if not alias.exists():
        pytest.skip("Case-sensitive storage")
    with pytest.raises(CompatibilityError, match="separate_store_required"):
        BASE.rebuild(root, alias / "cache")
    assert not (root / "cache").exists()
