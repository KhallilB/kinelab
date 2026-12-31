import json
from hashlib import sha256

import pytest

from kinelab import publication
from kinelab.admission import Policy, Source
from kinelab.ingest import ImportRequest
from kinelab.onboarding import guide_import

CSV = b"clip,metric,frame,length,unit\nsecret,stride,4,75,cm\n"
PROFILE = b"""schema = "mapping-v1"
source_unit = "cm"
target_unit = "m"
conversion = "cm_to_m"
timebase = {numerator = 1, denominator = 60}
[columns]
interval_id = "clip"
metric_id = "metric"
tick = "frame"
value = "length"
unit = "unit"
"""


def operator(store, csv=CSV, profile=PROFILE, purpose="import"):
    files = {"data": csv, "map": profile}
    people = frozenset({"actor"})
    policy = Policy(
        "v1",
        people,
        tuple(
            Source(key, sha256(data).hexdigest(), frozenset({purpose}), people, "test", ())
            for key, data in files.items()
        ),
    )
    return {
        "store": store,
        "request": ImportRequest(project="study", source_id="data", mapping_id="map"),
        "approved_project": "study",
        "split": "test",
        "current_policy": lambda: policy,
        "read": files.__getitem__,
    }


def test_offline_demo_previews_then_saves_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = guide_import(store=tmp_path, demo=True)
    assert result["status"] == "preview"
    assert list(tmp_path.iterdir()) == []
    token = result["preview_sha256"]
    assert f"kinelab ingest --demo --apply {token}" in result["message"]
    saved = guide_import(store=tmp_path, demo=True, apply=token)
    assert saved["status"] == "saved"
    assert [path.stem for path in tmp_path.rglob("*.json")] == [token]


def test_retry_after_lost_confirmation_checks_actual_receipt(tmp_path, monkeypatch):
    args = operator(tmp_path)
    token = guide_import(**args)["preview_sha256"]

    def lost(_):
        raise OSError("secret")

    with monkeypatch.context() as patch:
        patch.setattr(publication, "_sync_directory", lost)
        error = guide_import(**args, apply=token)
    assert error["code"] == "publication_unconfirmed"
    assert "secret" not in json.dumps(error)
    result = guide_import(**args, apply=token)
    assert (result["status"], result["code"]) == ("saved", "already_saved")
    assert result["preview_sha256"] == token
    (receipt,) = tmp_path.rglob("*.json")
    receipt.write_bytes(b"other")
    assert guide_import(**args, apply=token)["code"] == "import_conflict"
    assert receipt.read_bytes() == b"other"


@pytest.mark.parametrize(
    "args, code, field",
    [
        ({"profile": PROFILE.replace(b"60", b"0")}, "invalid_timebase", "timebase"),
        ({"profile": PROFILE.replace(b'source_unit = "cm"', b"")}, "missing_unit", "unit"),
        ({"csv": CSV.replace(b",unit", b"").replace(b",cm", b"")}, "schema_changed", "unit"),
        ({"csv": CSV.replace(b",cm", b",")}, "unit_mismatch", "unit"),
    ],
)
def test_actionable_error_and_explicit_reapproval(tmp_path, args, code, field):
    result = guide_import(**operator(tmp_path, **args))
    assert result["status"] == "invalid" and result["code"] == code
    assert field in result["next_step"] and result["next_step"] in result["message"]
    assert "secret" not in json.dumps(result)
    assert str(tmp_path) not in json.dumps(result)
    preview = guide_import(**operator(tmp_path))
    assert preview["rows"] == 1
    assert preview["source_unit"] == "cm" and preview["target_unit"] == "m"
    assert preview["timebase"] == {"numerator": 1, "denominator": 60}
    assert list(tmp_path.iterdir()) == []


def test_changed_approved_inputs_need_a_new_preview(tmp_path):
    token = guide_import(**operator(tmp_path))["preview_sha256"]
    changed = operator(tmp_path, csv=CSV.replace(b"75", b"80"))
    assert guide_import(**changed, apply=token)["code"] == "stale_preview"
    assert list(tmp_path.iterdir()) == []


def test_demo_cannot_approve_operator_inputs(tmp_path):
    args = operator(tmp_path, purpose="preview")
    args["read"] = lambda _: pytest.fail("opened denied input")
    assert guide_import(**args, demo=True)["status"] == "invalid"
    assert guide_import(**args)["code"] == "restricted_purpose"
    assert list(tmp_path.iterdir()) == []


def test_custom_demo_store_is_preserved_without_echoing_the_path(tmp_path):
    result = guide_import(store=tmp_path / "secret", demo=True)
    assert "--store" in result["next_step"]
    assert "--apply " + result["preview_sha256"] in result["next_step"]
    assert "secret" not in json.dumps(result)
    assert not list(tmp_path.iterdir())


def test_unprintable_clock_stops_before_confirmation(tmp_path):
    args = operator(
        tmp_path,
        csv=CSV.replace(b",4,", b",0,"),
        profile=PROFILE.replace(b"60", b"0x" + b"f" * 3600),
    )
    for apply in (None, "0" * 64):
        assert guide_import(**args, apply=apply)["code"] == "invalid_timebase"
    assert not list(tmp_path.iterdir())
