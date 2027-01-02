import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.admission import AdmissionError, Policy, Source
from kinelab.execution import ExecutionError, execute_sample
from kinelab.preview import ExperimentPreview, PreviewError
from kinelab.projects import Selection
from kinelab.publication import PublicationError, open_receipt
from kinelab.receipt import resolve_receipt
from kinelab.snapshot import capture


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "synthetic-motion").write_bytes(b"abc\x00\n")
    selection = Selection("demo", "coverage", root, "v1")
    participants = frozenset({"sample"})
    source = Source(
        "synthetic-motion",
        capture(root, "synthetic-motion").sha256,
        frozenset({"synthetic-measurement"}),
        participants,
        "test",
        (),
    )
    current = {"policy": Policy("v1", participants, (source,))}
    service = ExperimentPreview(
        lambda: selection,
        lambda selected: current["policy"],
        lambda selected, name: sha256((selected.root / name).read_bytes()).hexdigest(),
    )
    plan = service.preview()
    approved = {plan.fingerprint}
    store = tmp_path / "store"
    store.mkdir()

    def run(**kwargs):
        return execute_sample(
            service, plan, is_approved=approved.__contains__, store=store, **kwargs
        )

    return run, root, store, current, approved


def test_measures_only_approved_bytes_and_reopens_receipt(sample, monkeypatch):
    run, root, store, _, _ = sample
    monkeypatch.setenv("EXPERIMENT_FLAGS", "--replace")
    monkeypatch.setenv("PATH", str(root))
    launch = subprocess.Popen
    folders = []

    def observe(*args, **kwargs):
        folder = Path(kwargs["cwd"])
        assert not list(folder.iterdir())
        assert kwargs["env"] == {}
        folders.append(folder)
        return launch(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)
    first = run()
    assert run() != first
    assert len(set(folders)) == 2
    receipt = open_receipt(store, first, approved_project="demo")
    plan, inventory = resolve_receipt(receipt, root, approved_project="demo")
    assert plan == inventory
    assert inventory.windows == {"synthetic-motion"}
    assert (root / receipt.outputs[0].path).read_bytes() == b"5\n"


def forbid_spawn(*args, **kwargs):
    pytest.fail("a refused request launched a child")


@pytest.mark.parametrize("denied", ["policy", "approval", "input"])
def test_rechecks_after_waiting_for_cpu(sample, monkeypatch, denied):
    run, root, store, current, approved = sample

    @contextmanager
    def wait():
        if denied == "approval":
            approved.clear()
        elif denied == "input":
            (root / "synthetic-motion").write_bytes(b"other")
        else:
            current["policy"] = replace(current["policy"], participants=frozenset())
        yield

    monkeypatch.setattr(subprocess, "Popen", forbid_spawn)
    with pytest.raises((PreviewError, AdmissionError)):
        run(cpu_slot=wait())
    assert not list(store.iterdir())


def test_competing_writer_prevents_spawn(sample, monkeypatch):
    run, root, store, _, _ = sample
    holder = """
import fcntl, os
fd = os.open(".", os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
print("ready", flush=True)
input()
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-c", holder],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as writer:
        assert writer.stdout.readline() == b"ready\n"
        monkeypatch.setattr(subprocess, "Popen", forbid_spawn)
        with pytest.raises(ExecutionError, match="writer_busy"):
            run()
        writer.stdin.write(b"\n")
    assert not list(store.iterdir())


@pytest.mark.parametrize("output", [None, b"4\n"])
def test_failed_or_incorrect_measurement_never_publishes(sample, monkeypatch, output):
    run, _, store, _, _ = sample

    def fail(command, **kwargs):
        if output is None:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, output)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ExecutionError):
        run()
    assert not list(store.iterdir())


def test_failed_publication_leaves_no_unattached_sample(sample):
    run, root, store, _, _ = sample
    store.rmdir()
    with pytest.raises(PublicationError, match="store_unavailable"):
        run()
    assert list(root.iterdir()) == [root / "synthetic-motion"]


def test_uncertain_publication_preserves_visible_evidence(sample, monkeypatch):
    run, root, store, _, _ = sample

    def fail_sync(directory):
        raise OSError

    monkeypatch.setattr("kinelab.publication._sync_directory", fail_sync)
    with pytest.raises(PublicationError, match="publication_unconfirmed"):
        run()
    (folder,) = root.glob("run-*")
    receipt = open_receipt(store, folder.name, approved_project="demo")
    resolve_receipt(receipt, root, approved_project="demo")


def test_redirected_project_after_preview_prevents_read_and_spawn(sample, monkeypatch):
    run, root, store, _, _ = sample
    other = root.with_name("other")
    other.mkdir()
    source = other / "synthetic-motion"
    source.write_bytes((root / source.name).read_bytes())
    root.rename(root.with_name("original"))
    root.symlink_to(other, target_is_directory=True)

    def forbid_read(path):
        pytest.fail("read through the redirected project")

    monkeypatch.setattr(Path, "read_bytes", forbid_read)
    monkeypatch.setattr(subprocess, "Popen", forbid_spawn)

    with pytest.raises(ExecutionError, match="stale_root"):
        run()
    assert list(other.iterdir()) == [source]
    assert not list(store.iterdir())


def test_replaced_locked_directory_prevents_attachment(sample, monkeypatch):
    run, root, store, _, _ = sample
    launch = subprocess.run

    def replace_directory(*args, **kwargs):
        result = launch(*args, **kwargs)
        original = root.rename(root.with_name("original"))
        root.mkdir()
        source = root / "synthetic-motion"
        source.write_bytes((original / source.name).read_bytes())
        return result

    monkeypatch.setattr(subprocess, "run", replace_directory)
    with pytest.raises(ExecutionError, match="stale_root"):
        run()
    assert list(root.iterdir()) == [root / "synthetic-motion"]
    assert not list(store.iterdir())


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory"])
def test_digest_only_provider_cannot_read_unsafe_input(sample, monkeypatch, kind):
    run, root, store, _, _ = sample
    source = root / "synthetic-motion"
    other = source.rename(root.parent / "other-motion")
    if kind == "symlink":
        source.symlink_to(other)
    elif kind == "hardlink":
        source.hardlink_to(other)
    else:
        source.mkdir()

    def forbid_read(path):
        pytest.fail("digest provider read unsafe input")

    monkeypatch.setattr(Path, "read_bytes", forbid_read)
    monkeypatch.setattr(subprocess, "Popen", forbid_spawn)
    with pytest.raises(ExecutionError, match="invalid_input"):
        run()
    assert not list(store.iterdir())
