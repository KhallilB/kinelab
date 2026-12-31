import json
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from kinelab.admission import Admission, AdmissionError, Policy, Source
from kinelab.ingest import ImportReceipt, ImportRequest, preview_import, publish_import
from kinelab.publication import PublicationError, open_receipt, publish_receipt
from kinelab.receipt import ReceiptError

_SOURCE = b'clip,metric,frame,length,unit\n"001",stride,4,75,cm\n1,stride,6,20,cm\n'
_MAPPING = b"""schema = "mapping-v1"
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


def _digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def admitted(tmp_path):
    files = {"motion": tmp_path / "motion.csv", "profile": tmp_path / "mapping.toml"}
    files["motion"].write_bytes(_SOURCE)
    files["profile"].write_bytes(_MAPPING)
    participants = frozenset({"synthetic"})
    policy = Policy(
        "v1",
        participants,
        tuple(
            Source(
                source_id,
                _digest(path.read_bytes()),
                frozenset({"import", "preview"}),
                participants,
                "test",
                (),
            )
            for source_id, path in files.items()
        ),
    )
    store = tmp_path / "store"
    store.mkdir()
    return files, policy, store


def _read(files):
    return lambda source_id: files[source_id].read_bytes()


@pytest.mark.parametrize("revision", [None, "synthetic-engine-v2"])
def test_import_round_trips_original_row_without_implying_execution(
    admitted, tmp_path, revision
):
    files, policy, store = admitted
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    inventory = gate.approve(("motion", "profile"), "import", "test")
    request = ImportRequest(
        project="movement", source_id="motion", mapping_id="profile", engine_revision=revision
    )

    preview = preview_import(request, gate, inventory, read, approved_project="movement")
    path = publish_import(
        request, preview, gate, inventory, read, store, approved_project="movement"
    )
    saved = path.read_bytes()
    receipt = ImportReceipt.model_validate_json(saved)

    assert receipt == preview
    assert (receipt.origin, receipt.execution_status) == ("imported_observation", "unverified")
    assert receipt.request.engine_revision == revision
    assert (receipt.source.id, receipt.source.sha256, receipt.source.size) == (
        "motion",
        _digest(_SOURCE),
        len(_SOURCE),
    )
    assert receipt.mapping_sha256 == _digest(_MAPPING)
    assert receipt.schema_sha256 == _digest(b'["clip","frame","length","metric","unit"]')
    first, second = receipt.rows
    assert (first.source_row, second.source_row) == (2, 3)
    assert (first.measurement.interval_id, second.measurement.interval_id) == ("001", "1")
    assert first.measurement.metric_id == "stride"
    assert first.measurement.seconds == Fraction(1, 15)
    assert (first.measurement.value, first.measurement.unit) == (Fraction(3, 4), "m")

    with pytest.raises(PublicationError, match="^import_exists$"):
        publish_import(
            request, preview, gate, inventory, read, store, approved_project="movement"
        )
    assert path.read_bytes() == saved
    with pytest.raises(PublicationError, match="^run_unavailable$"):
        open_receipt(store, path.stem, approved_project="movement")
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        publish_receipt(saved, tmp_path, store, approved_project="movement")
    promoted = json.loads(saved) | {"execution_status": "verified"}
    with pytest.raises(ValidationError):
        ImportReceipt.model_validate_json(json.dumps(promoted))

    run_root = Path(__file__).resolve().parents[2] / "examples" / "verified-run"
    run = json.loads((run_root / "receipt.json").read_bytes()) | {"run_id": path.stem}
    run_path = publish_receipt(json.dumps(run), run_root, store, approved_project="movement")
    assert open_receipt(store, path.stem, approved_project="movement").run_id == path.stem
    assert path.read_bytes() == saved
    run_path.write_bytes(saved)
    with pytest.raises(ReceiptError, match="^invalid_receipt$"):
        open_receipt(store, path.stem, approved_project="movement")


@pytest.mark.parametrize(
    "source_id,offset,replacement", [("motion", -5, b"1"), ("profile", -3, b"X")]
)
def test_one_changed_byte_after_preview_blocks_publication(
    admitted, source_id, offset, replacement
):
    files, policy, store = admitted
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    inventory = gate.approve(("motion", "profile"), "import", "test")
    request = ImportRequest(project="locomotion", source_id="motion", mapping_id="profile")
    preview = preview_import(request, gate, inventory, read, approved_project="locomotion")

    original = files[source_id].read_bytes()
    changed = original[:offset] + replacement + original[offset + 1 :]
    assert len(changed) == len(original) and changed != original
    files[source_id].write_bytes(changed)

    with pytest.raises(AdmissionError, match="^stale_input$"):
        publish_import(
            request, preview, gate, inventory, read, store, approved_project="locomotion"
        )
    assert list(store.iterdir()) == []


def test_preview_approval_cannot_be_used_to_publish_and_revocation_is_rechecked(admitted):
    files, policy, store = admitted
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    request = ImportRequest(project="locomotion", source_id="motion", mapping_id="profile")

    preview_only = gate.approve(("motion", "profile"), "preview", "test")
    with pytest.raises(AdmissionError, match="^restricted_purpose$"):
        preview_import(request, gate, preview_only, read, approved_project="locomotion")

    inventory = gate.approve(("motion", "profile"), "import", "test")
    preview = preview_import(request, gate, inventory, read, approved_project="locomotion")
    policy = replace(policy, revision="v2", participants=frozenset())
    with pytest.raises(AdmissionError, match="^stale_policy$"):
        publish_import(
            request, preview, gate, inventory, read, store, approved_project="locomotion"
        )
    assert list(store.iterdir()) == []


def test_import_refuses_extra_approved_inputs_before_reading(admitted, tmp_path):
    files, policy, store = admitted
    files["extra"] = tmp_path / "unrelated.csv"
    files["extra"].write_bytes(b"synthetic unrelated input")
    policy = replace(
        policy,
        sources=(
            *policy.sources,
            replace(policy.sources[0], id="extra", sha256=_digest(files["extra"].read_bytes())),
        ),
    )
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    inventory = gate.approve(("motion", "profile", "extra"), "import", "test")
    request = ImportRequest(project="movement", source_id="motion", mapping_id="profile")

    def unexpected_read(source_id):
        pytest.fail(f"rejected import read {source_id}")

    read = unexpected_read
    with pytest.raises(AdmissionError, match="^invalid_import_inputs$"):
        preview_import(request, gate, inventory, read, approved_project="movement")
    assert list(store.iterdir()) == []


def test_cross_project_import_refuses_before_reading_or_writing(admitted):
    files, policy, store = admitted
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    inventory = gate.approve(("motion", "profile"), "import", "test")
    request = ImportRequest(project="movement", source_id="motion", mapping_id="profile")
    preview = preview_import(request, gate, inventory, read, approved_project="movement")
    other = request.model_copy(update={"project": "other"})
    other_preview = preview.model_copy(update={"request": other})

    def unexpected_read(source_id):
        pytest.fail(f"cross-project import read {source_id}")

    read = unexpected_read
    with pytest.raises(AdmissionError, match="^project_mismatch$"):
        preview_import(other, gate, inventory, read, approved_project="movement")
    with pytest.raises(AdmissionError, match="^project_mismatch$"):
        publish_import(
            other, other_preview, gate, inventory, read, store, approved_project="movement"
        )
    with pytest.raises(AdmissionError, match="^project_mismatch$"):
        publish_import(
            request, other_preview, gate, inventory, read, store, approved_project="movement"
        )
    assert list(store.iterdir()) == []


def test_import_refuses_a_fraction_that_cannot_round_trip(admitted):
    files, policy, store = admitted
    data = _SOURCE.replace(b"75,cm", b"0." + b"0" * 4298 + b"1,cm")
    files["motion"].write_bytes(data)
    motion, profile = policy.sources
    policy = replace(policy, sources=(replace(motion, sha256=_digest(data)), profile))
    read = _read(files)
    gate = Admission(lambda: policy, lambda source_id: _digest(read(source_id)))
    inventory = gate.approve(("motion", "profile"), "import", "test")
    request = ImportRequest(project="movement", source_id="motion", mapping_id="profile")
    preview = preview_import(request, gate, inventory, read, approved_project="movement")

    with pytest.raises(PublicationError, match="^invalid_import_receipt$"):
        publish_import(
            request, preview, gate, inventory, read, store, approved_project="movement"
        )
    assert list(store.iterdir()) == []
