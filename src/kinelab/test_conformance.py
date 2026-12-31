"""Check two approved projects on the same local host."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest

from kinelab import execution, isolation
from kinelab.admission import Admission, Policy, Source
from kinelab.preview import ExperimentPreview
from kinelab.projects import resolve_project

RUN_ID = "run-" + "a" * 64


@pytest.fixture
def projects(tmp_path):
    registry = tmp_path / "registry.toml"
    entries = ['schema = "projects-v1"']
    for project, data in [("stride", b"step\n"), ("flight", b"takeoff\nlanding\n")]:
        root = tmp_path / project
        root.mkdir()
        (root / "store").mkdir()
        (root / "synthetic-motion").write_bytes(data)
        entries.append(
            f'[projects.{project}]\nroot = "{project}"\n'
            'policy_version = "v1"\ncapabilities = ["coverage"]'
        )
    registry.write_text("\n".join(entries))
    return registry


def _inputs(registry, project):
    selection = resolve_project(registry, {"project": project, "capability": "coverage"})

    def read(name):
        return (selection.root / name).read_bytes()

    def identify(name):
        return sha256(read(name)).hexdigest()

    people = frozenset({"sample"})
    source = Source(
        "synthetic-motion",
        identify("synthetic-motion"),
        frozenset({"synthetic-measurement", "preview"}),
        people,
        "test",
        (),
    )
    return selection, Policy("v1", people, (source,)), read, identify


def _run(registry, project):
    selection, policy, _, identify = _inputs(registry, project)
    service = ExperimentPreview(
        lambda: selection, lambda _: policy, lambda _, key: identify(key)
    )
    plan = service.preview()
    return execution.execute_sample(
        service,
        plan,
        is_approved=lambda key: key == plan.fingerprint,
        store=selection.root / "store",
        reserved_run_id=RUN_ID,
    )


def _verify(registry, project, expected):
    root = registry.parent / project
    (path,) = (root / "store").rglob("*.json")
    payload = path.read_bytes()
    result = subprocess.run(
        [
            "kinelab",
            "verify",
            path.relative_to(root),
            "--registry",
            registry,
            "--project",
            project,
            "--sha256",
            sha256(payload).hexdigest(),
            "--json",
        ],
        capture_output=True,
        timeout=10,
        check=True,
    )
    assert json.loads(result.stdout)["code"] == "digest_matched"
    receipt = json.loads(payload)
    assert receipt["run_id"] == RUN_ID
    (output,) = receipt["outputs"]
    assert (root / output["path"]).read_bytes() == expected
    return root / receipt["dataset"]["path"]


def test_same_run_id_progresses_in_another_project_but_has_one_writer(projects, monkeypatch):
    measuring, release = Event(), Event()
    measure = execution._measure

    def pause_stride(data):
        if data == b"step\n":
            measuring.set()
            assert release.wait(15)
        return measure(data)

    monkeypatch.setattr(execution, "_measure", pause_stride)
    with ThreadPoolExecutor(max_workers=1) as pool:
        stride = pool.submit(_run, projects, "stride")
        try:
            assert measuring.wait(5)
            assert _run(projects, "flight") == RUN_ID
            with pytest.raises(execution.WriterBusy):
                _run(projects, "stride")
        finally:
            release.set()
        assert stride.result() == RUN_ID
    _verify(projects, "stride", b"5\n")
    _verify(projects, "flight", b"16\n")


@pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="isolation_unavailable: requires the macOS sandbox",
)
def test_restricted_stride_preview_cannot_open_verified_flight_dataset(projects, monkeypatch):
    _run(projects, "flight")
    sentinel = _verify(projects, "flight", b"16\n")
    assert sentinel.read_bytes() == b"takeoff\nlanding\n"
    probe = projects.parent / "probe"
    subprocess.run(
        ["/usr/bin/cc", "-x", "c", "-", "-o", probe],
        input=r"""
        #include <errno.h>
        #include <stdio.h>
        int main(int argc, char **argv) {
            FILE *allowed = fopen(argv[2], "r");
            if (!allowed || fgetc(allowed) != 's') return 1;
            puts(!fopen(argv[1], "r") && errno == EPERM ? "73" : "0");
        }
        """,
        text=True,
        check=True,
    )
    monkeypatch.setattr(isolation, "_ADAPTER", (str(probe), str(sentinel)))
    _, policy, read, identify = _inputs(projects, "stride")
    gate = Admission(lambda: policy, identify)
    inventory = gate.approve(("synthetic-motion",), "preview", "test")
    assert isolation.count_lines(gate, inventory, read) == 73
