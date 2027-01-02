import json
import shutil
import subprocess
import sys
from concurrent.futures import CancelledError
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import pytest

from kinelab.admission import Policy, Source
from kinelab.execution import ExecutionError, _writer, execute_sample
from kinelab.preview import ExperimentPreview, PreviewError
from kinelab.projects import Selection
from kinelab.publication import PublicationError
from kinelab.recovery import Recovery, recover_sample
from kinelab.snapshot import capture


def sample(root, project="demo"):
    selection = Selection(project, "coverage", root, "v1")
    people = frozenset({"sample"})
    source = Source(
        "synthetic-motion",
        capture(root, "synthetic-motion").sha256,
        frozenset({"synthetic-measurement"}),
        people,
        "test",
        (),
    )
    return ExperimentPreview(
        lambda: selection,
        lambda selected: Policy("v1", people, (source,)),
        lambda selected, name: capture(selected.root, name).sha256,
    )


def request(root, job="one", state="ready", *, approved=True, project="demo", cpu_slot=None):
    service = sample(root, project)
    plan = service.preview()
    return recover_sample(
        service,
        plan,
        job_id=job,
        store=root / "store",
        host_state=state if callable(state) else lambda: state,
        is_approved=lambda key: approved and key == plan.fingerprint,
        cpu_slot=cpu_slot,
    )


@pytest.fixture
def run(tmp_path):
    (tmp_path / "synthetic-motion").write_bytes(b"demo")
    (tmp_path / "store").mkdir()
    return partial(request, tmp_path)


def lose_ack(directory):
    if list(directory.glob("*.json")):
        raise OSError


def test_missing_preview_input_does_not_expose_project_path(tmp_path, run):
    service = sample(tmp_path)
    plan = service.preview()
    (tmp_path / "synthetic-motion").unlink()
    with pytest.raises(ExecutionError, match="^invalid_input$"):
        recover_sample(
            service,
            plan,
            job_id="one",
            store=tmp_path / "store",
            host_state=lambda: "ready",
            is_approved=lambda _: True,
        )


def test_lost_publication_ack_reopens_verified_result_once(tmp_path, run, monkeypatch):
    writes = []
    write = Path.write_bytes

    def observe(path, data):
        if path.name == "bytes":
            writes.append(path.parent.name)
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", observe)
    monkeypatch.setattr("kinelab.publication._sync_directory", lose_ack)
    with pytest.raises(PublicationError, match="publication_unconfirmed"):
        run()
    assert run() == run(state="completed") == Recovery("verified", writes[0])
    with pytest.raises(PreviewError, match="approval_required"):
        run(approved=False)
    (tmp_path / writes[0] / "bytes").unlink()
    assert run() == Recovery("unconfirmed")
    assert len(writes) == 1


def test_cancel_mid_write_then_restart_preserves_previous_result(tmp_path, run, monkeypatch):
    prior = run()
    write = Path.write_bytes

    def cancel(path, data):
        if path.name == "bytes":
            write(path, data[:1])
            raise CancelledError
        return write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", cancel)
        with pytest.raises(CancelledError):
            run("two")
    assert prior.state == "verified"
    subprocess.run(
        [sys.executable, __file__, str(tmp_path), prior.run_id], check=True, timeout=10
    )


def test_claim_precedes_work_and_blocks_concurrent_delivery(run):
    @contextmanager
    def slot():
        assert run() == Recovery("unconfirmed")
        assert run(state="running") == Recovery("pending")
        yield

    assert run(cpu_slot=slot()).state == "verified"


def test_job_is_project_scoped_and_cannot_change_plans(tmp_path, run):
    first = run()
    second = run(project="other")
    assert first.run_id != second.run_id
    (tmp_path / "synthetic-motion").write_bytes(b"changed")
    assert run() == Recovery("unconfirmed")


@pytest.mark.parametrize("state", ["unknown", "completed", "running", "failed", "cancelled"])
def test_only_ready_host_can_start_a_new_job(run, state, tmp_path):
    assert run(state=state).run_id is None
    assert not list(tmp_path.glob("run-*"))


def test_reservation_cannot_escape_or_overwrite_existing_result(tmp_path, run):
    prior = run()
    service = sample(tmp_path)
    plan = service.preview()
    for identity in ("../escape", prior.run_id):
        with pytest.raises(ExecutionError):
            execute_sample(
                service,
                plan,
                store=tmp_path / "store",
                is_approved=lambda _: True,
                reserved_run_id=identity,
            )
    assert run() == prior


def test_cancellation_while_waiting_prevents_measurement(tmp_path, run):
    state = "ready"

    @contextmanager
    def slot():
        nonlocal state
        state = "cancelled"
        yield

    assert run(state=lambda: state, cpu_slot=slot()) == Recovery("interrupted")
    assert not list(tmp_path.glob("run-*"))


@pytest.mark.parametrize("lost_ack", [False, True])
def test_cancellation_during_publication_cannot_report_success(run, monkeypatch, lost_ack):
    state = "ready"
    write = Path.write_bytes

    def cancel(path, data):
        nonlocal state
        if path.name == "bytes":
            state = "cancelled"
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", cancel)
    if lost_ack:
        monkeypatch.setattr("kinelab.publication._sync_directory", lose_ack)
        with pytest.raises(PublicationError, match="publication_unconfirmed"):
            run(state=lambda: state)
    else:
        assert run(state=lambda: state) == Recovery("interrupted")
    assert run() == Recovery("interrupted")


def test_cancel_while_verifying_blocks_future_ready_replay(run, monkeypatch):
    from kinelab import recovery

    state = "ready"
    resolve = recovery.resolve_receipt

    def cancel(*args, **kwargs):
        nonlocal state
        result = resolve(*args, **kwargs)
        state = "cancelled"
        return result

    monkeypatch.setattr(recovery, "resolve_receipt", cancel)
    assert run(state=lambda: state) == Recovery("interrupted")
    assert run() == Recovery("interrupted")


@pytest.mark.parametrize("remaining", ["run", "receipt", "both"])
def test_lost_claim_cannot_relaunch_or_replace_orphaned_results(
    tmp_path, run, monkeypatch, remaining
):
    from kinelab import execution

    launches = []
    measure = execution._measure

    def count(data):
        launches.append(data)
        return measure(data)

    monkeypatch.setattr(execution, "_measure", count)
    first = run()
    (claim,) = (tmp_path / "store").rglob("request-v1-*")
    (receipt,) = claim.parent.glob("*.json")
    claim.unlink()
    if remaining == "receipt":
        (tmp_path / first.run_id).rename(tmp_path / "unavailable")
    elif remaining == "run":
        receipt.unlink()

    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    assert run() == Recovery("unconfirmed")
    assert launches == [b"demo"]
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before


def test_busy_writer_does_not_consume_the_job(tmp_path, run):
    with _writer(tmp_path), pytest.raises(ExecutionError, match="writer_busy"):
        run()
    assert run().state == "verified"


@pytest.mark.parametrize("different_input", [False, True])
def test_cannot_substitute_valid_receipt_from_another_plan(tmp_path, run, different_input):
    first = run()
    other = tmp_path / "other"
    other.mkdir()
    (other / "synthetic-motion").write_bytes(b"other" if different_input else b"demo")
    store = other / "store"
    store.mkdir()
    service = sample(other)
    execute_sample(
        service,
        service.preview(),
        store=store,
        is_approved=lambda _: True,
        reserved_run_id=first.run_id,
    )
    if different_input:
        (original,) = (tmp_path / "store" / "demo").glob("*.json")
        (substitute,) = (store / "demo").glob("*.json")
        receipt = json.loads(substitute.read_bytes())
        receipt["policy"] = json.loads(original.read_bytes())["policy"]
        substitute.write_text(json.dumps(receipt))
        shutil.copyfile(tmp_path / receipt["policy"]["path"], other / receipt["policy"]["path"])
    shutil.copytree(other / first.run_id, tmp_path / first.run_id, dirs_exist_ok=True)
    shutil.copytree(store, tmp_path / "store", dirs_exist_ok=True)
    assert run() == Recovery("unconfirmed")


if __name__ == "__main__":
    reopen = partial(request, Path(sys.argv[1]))
    assert reopen("two", "cancelled") == Recovery("interrupted")
    assert reopen("two", "ready") == Recovery("interrupted")
    assert reopen("one", "completed") == Recovery("verified", sys.argv[2])
