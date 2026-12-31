from dataclasses import replace
from pathlib import Path

import pytest

from kinelab import execution
from kinelab.admission import AdmissionError, Policy, Source
from kinelab.batch import Batch, Shard
from kinelab.preview import ExperimentPreview, PreviewError
from kinelab.projects import Selection
from kinelab.snapshot import capture


def shard(root, policies, project="demo"):

    root.mkdir()
    (root / "synthetic-motion").write_bytes(root.name.encode())
    (root / "parent").write_bytes(b"synthetic parent")
    people = frozenset({"sample"})
    parent = Source(
        "parent",
        capture(root, "parent").sha256,
        frozenset({"synthetic-measurement"}),
        people,
        "test",
        (),
    )
    motion = replace(
        parent,
        id="synthetic-motion",
        parents=("parent",),
        sha256=capture(root, "synthetic-motion").sha256,
    )
    policies[root.name] = Policy("v1", people, (parent, motion))
    service = ExperimentPreview(
        lambda: Selection(project, "coverage", root, "v1"),
        lambda _: policies[root.name],
        lambda _, name: capture(root, name).sha256,
    )
    return Shard(root.name, service, service.preview())


@pytest.fixture
def suspended(tmp_path, monkeypatch):
    policies = {}
    store = tmp_path / "store"
    store.mkdir()
    batch = Batch(store, tuple(shard(tmp_path / name, policies) for name in ("one", "two")))
    launches = []
    measure = execution._measure

    def count(data):
        launches.append(data)
        return measure(data)

    monkeypatch.setattr(execution, "_measure", count)
    approved = batch.fingerprint
    states = {"one": "ready", "two": "ready"}
    options = {"is_approved": lambda key: key == approved, "host_state": states.__getitem__}
    work = batch.resume(**options)
    first = next(work)
    work.close()
    assert first.state == "verified" and launches == [b"one"]
    states["one"] = "completed"
    return batch, options, first, launches, policies


def saved(root):
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def test_resume_reopens_first_receipt_and_measures_only_second_shard(suspended, tmp_path):
    batch, options, first, launches, _ = suspended
    before = saved(tmp_path)
    resumed, second = batch.resume(**options)
    assert resumed == first
    assert second.state == "verified" and second.run_id != first.run_id
    assert before.items() <= saved(tmp_path).items()
    assert list(batch.resume(**options)) == [first, second]
    assert launches == [b"one", b"two"]


@pytest.mark.parametrize("change", ["split", "parent", "input"])
def test_change_in_pending_shard_blocks_even_first_checkpoint(
    suspended, tmp_path, monkeypatch, change
):
    batch, options, _, launches, policies = suspended
    policy = policies["two"]
    parent, motion = policy.sources
    if change == "input":
        (tmp_path / "two" / "synthetic-motion").write_bytes(b"changed")
    elif change == "split":
        policies["two"] = replace(policy, sources=(parent, replace(motion, split="train")))
    else:
        policies["two"] = replace(
            policy, sources=(replace(parent, purposes=frozenset()), motion)
        )
    before = saved(tmp_path)
    original = Path.open

    def guard(path, *args, **kwargs):
        if path.is_relative_to(batch.store) or path.parent.name.startswith("run-"):
            pytest.fail("read checkpoint before re-admission")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", guard)
        with pytest.raises(AdmissionError):
            list(batch.resume(**options))
    assert launches == [b"one"] and saved(tmp_path) == before


def test_changed_checkpoint_identity_requires_new_approval(suspended):
    batch, options, _, launches, _ = suspended
    one, two = batch.shards
    changed = replace(batch, shards=(replace(one, job_id="other"), two))
    with pytest.raises(PreviewError, match="approval_required"):
        list(changed.resume(**options))
    assert launches == [b"one"]


def test_corrupt_checkpoint_stops_before_pending_work(suspended, tmp_path):
    batch, options, first, launches, _ = suspended
    (tmp_path / "one" / first.run_id / "bytes").write_bytes(b"changed")
    before = saved(tmp_path)
    (stopped,) = batch.resume(**options)
    assert stopped.state == "unconfirmed"
    assert launches == [b"one"] and saved(tmp_path) == before


@pytest.mark.parametrize("case", ["duplicate", "project"])
def test_invalid_batch_stops_before_starting_any_shard(tmp_path, case):
    one = shard(tmp_path / "one", {})
    two = shard(tmp_path / "two", {}, project="another" if case == "project" else "demo")
    if case == "duplicate":
        two = replace(two, job_id=one.job_id)
    before = saved(tmp_path)
    with pytest.raises(ValueError, match="invalid_batch"):
        batch = Batch(tmp_path / "store", (one, two))
        list(batch.resume(is_approved=lambda _: True, host_state=lambda _: "ready"))
    assert saved(tmp_path) == before


def test_cancelled_pending_shard_never_launches_on_retry(suspended):
    batch, options, first, launches, _ = suspended
    cancelled = {"one": "completed", "two": "cancelled"}
    options_cancelled = options | {"host_state": cancelled.__getitem__}
    resumed, stopped = batch.resume(**options_cancelled)
    assert resumed == first and stopped.state == "interrupted"
    assert list(batch.resume(**options)) == [first, stopped]
    assert launches == [b"one"]


def test_revoked_batch_approval_stops_between_shards(suspended):
    batch, options, _, launches, _ = suspended
    granted = True
    work = batch.resume(**(options | {"is_approved": lambda _: granted}))
    assert next(work).state == "verified"
    granted = False
    with pytest.raises(PreviewError, match="approval_required"):
        next(work)
    assert launches == [b"one"]


@pytest.mark.parametrize("change", ["modified", "removed", "lost_claim"])
def test_suspended_iterator_rechecks_previous_result_without_relaunch(
    suspended, tmp_path, change
):
    batch, options, first, launches, _ = suspended
    states = {"one": "completed", "two": "ready"}
    work = batch.resume(**(options | {"host_state": states.__getitem__}))
    assert next(work) == first
    if change == "modified":
        (tmp_path / "one" / first.run_id / "bytes").write_bytes(b"changed")
    elif change == "removed":
        (receipt,) = batch.store.rglob("*.json")
        receipt.unlink()
    else:
        states["one"] = "ready"
        (claim,) = batch.store.rglob("request-v1-*")
        claim.unlink()
    before = saved(tmp_path)
    assert next(work).state == "unconfirmed"
    assert list(work) == []
    assert launches == [b"one"] and saved(tmp_path) == before
