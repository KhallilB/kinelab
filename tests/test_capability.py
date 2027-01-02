import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab import capability
from kinelab.admission import Admission, AdmissionError, Policy, Source
from kinelab.pool import Window
from kinelab.publication import open_receipt, publish_receipt
from kinelab.receipt import resolve_receipt
from kinelab.snapshot import capture


def row(name, start, actor="actor"):
    window = {
        "source": "recording",
        "family": name,
        "plan": {
            "actors": [actor],
            "start_frame": start,
            "end_frame": start + 10,
            "max_hidden_frames": 1,
            "limits": [
                {"family": family, "direction": "maximum", "value": 4, "unit": unit}
                for family, unit in (
                    ("floor", "mm"),
                    ("reprojection", "px"),
                    ("recovery", "s"),
                    ("clearance", "cm"),
                )
            ],
        },
        "visibility": [
            {"actor": actor, "start_frame": start, "end_frame": start + 10, "visible": True}
        ],
        "readings": [],
    }
    return f"{name}\t{json.dumps(window)}\n".encode()


DATA = row("walk", 0) + row("turn", 10)
mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="requires the macOS sandbox",
)


def approved(data=DATA, purpose="train"):
    source = Source(
        "recording",
        sha256(data).hexdigest(),
        frozenset({purpose}),
        frozenset({"actor"}),
        "train",
        (),
    )
    policy = Policy("v1", source.participants, (source,))
    gate = Admission(lambda: policy, lambda _: source.sha256)
    return gate, gate.approve(("recording",), purpose, "train"), lambda _: data


def test_listing_preview_and_unknown_provider_never_launch_or_read(tmp_path, monkeypatch):
    marker = tmp_path / "ran"
    sentinel = tmp_path / "cut"
    sentinel.write_text(f'#!/bin/sh\n/usr/bin/touch "{marker}"\n')
    sentinel.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("launched"))
    gate, inventory, _ = approved()
    assert ("cut", "v1") in capability.available_providers()
    assert capability.preview_provider("cut", "v1") == ("/usr/bin/cut", "-f", "2")
    for name, version in [("cut", "v2"), (str(sentinel), "v1")]:
        with pytest.raises(ValueError, match="^unknown_provider$"):
            capability.export_windows(
                gate, inventory, lambda _: pytest.fail("read"), provider=name, version=version
            )
    assert not marker.exists()


def test_preview_grant_cannot_read_training_data():
    gate, inventory, _ = approved(purpose="preview")
    with pytest.raises(AdmissionError, match="restricted_purpose"):
        capability.export_windows(
            gate, inventory, lambda _: pytest.fail("read"), provider="cut", version="v1"
        )


@mac
def test_export_inventory(tmp_path):
    windows = capability.export_windows(*approved(), provider="cut", version="v1")
    assert set(windows) == {"walk", "turn"}
    assert windows["turn"].plan.actors == ("actor",)
    assert (windows["turn"].plan.start_frame, windows["turn"].plan.end_frame) == (10, 20)
    assert windows["walk"].visibility[0].visible

    def artifact(name, data):
        (tmp_path / name).write_bytes(data)
        return {"id": name, **capture(tmp_path, name).model_dump()}

    dataset = artifact("dataset", DATA)
    evaluator = artifact("evaluator", b"cut v1")
    context = (
        'schema = "coverage-v1"\nsplit = "train"\n'
        f'dataset_sha256 = "{dataset["sha256"]}"\n'
        f'evaluator_sha256 = "{evaluator["sha256"]}"\n'
    )
    output = json.dumps({key: w.model_dump(mode="json") for key, w in windows.items()})
    receipt = {
        "schema": "run-receipt-v1",
        "run_id": "export-1",
        "project": "demo",
        "dataset": dataset,
        "evaluator": evaluator,
        "code": artifact("code", Path(capability.__file__).read_bytes()),
        "environment_lock": artifact(
            "environment", sha256(Path("/usr/bin/cut").read_bytes()).digest()
        ),
        "policy": artifact("policy", b"v1"),
        "seed": 0,
        "invocation": {
            "entrypoint": "cut",
            "arguments": [{"option": "input", "artifact_id": "dataset"}],
        },
        "inputs": [],
        "outputs": [artifact("windows", output.encode())],
        "plan": artifact("plan", (context + 'windows = ["walk", "turn"]').encode()),
        "inventory": artifact(
            "inventory", (context + "windows = " + json.dumps(list(windows))).encode()
        ),
        "model": {"kind": "absent"},
    }
    store = tmp_path / "store"
    store.mkdir()
    publish_receipt(json.dumps(receipt), tmp_path, store, approved_project="demo")
    saved = open_receipt(store, "export-1", approved_project="demo")
    plan, actual = resolve_receipt(saved, tmp_path, approved_project="demo")
    assert plan == actual
    restored = json.loads((tmp_path / saved.outputs[0].path).read_bytes())
    assert Window.model_validate_json(json.dumps(restored["turn"])) == windows["turn"]


@mac
@pytest.mark.parametrize("data", [row("walk", 0) * 2, row("turn", 0, "other"), b"bad\n"])
def test_reject_ambiguous_or_unapproved_rows(data):
    with pytest.raises(ValueError, match="^invalid_export$"):
        capability.export_windows(*approved(data), provider="cut", version="v1")


@mac
def test_reject_unapproved_actor_in_quality_record():
    data = DATA.replace(b'"actor": "actor"', b'"actor": "other"', 1)
    with pytest.raises(ValueError, match="^invalid_export$"):
        capability.export_windows(*approved(data), provider="cut", version="v1")


@mac
def test_provider_cannot_silently_drop_a_row(monkeypatch):
    launch = subprocess.run

    def truncate(*args, **kwargs):
        result = launch(*args, **kwargs)
        result.stdout = result.stdout.splitlines(keepends=True)[0]
        return result

    monkeypatch.setattr(subprocess, "run", truncate)
    with pytest.raises(ValueError, match="^invalid_export$"):
        capability.export_windows(*approved(), provider="cut", version="v1")
