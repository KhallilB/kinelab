import hashlib
from dataclasses import replace

import pytest

from kinelab.admission import Admission, AdmissionError, Policy, Source


def source(name, *parents):
    return Source(
        id=name,
        sha256=hashlib.sha256(name.encode()).hexdigest(),
        purposes=frozenset({"train"}),
        participants=frozenset({"person-a"}),
        split="development",
        parents=parents,
    )


walk = source("walk")
raw = source("raw")
trim = source("trim", "raw")
turn = source("turn", "trim")
policy = Policy("v1", frozenset({"person-a"}), (walk, raw, trim, turn))


def test_restricted_ancestor_blocks_every_read_in_a_mixed_batch():
    restricted = replace(raw, purposes=frozenset({"review"}))
    current = replace(policy, sources=(walk, restricted, trim, turn))
    reads = []
    gate = Admission(lambda: current, reads.append)
    with pytest.raises(AdmissionError, match="purpose"):
        approved = gate.approve(("walk", "turn"), "train", "development")
        gate.use(approved, reads.append)
    assert reads == []


def identify(name):
    return hashlib.sha256(name.encode()).hexdigest()


def recording_identity(calls):
    def record(name):
        calls.append(name)
        return identify(name)

    return record


def test_only_requested_bytes_are_returned_with_lineage_recorded():
    gate = Admission(lambda: policy, identify)
    approved = gate.approve(("turn", "walk"), "train", "development")
    assert approved.sources == (raw, trim, turn, walk)
    assert approved.revision == "v1"
    assert gate.use(approved, str.encode) == (b"turn", b"walk")


@pytest.mark.parametrize(
    "required, sources",
    [
        ((), ()),
        (("turn",), (turn, trim)),
        (("turn",), (turn, trim, source("raw", "turn"))),
        (("turn",), (turn, trim, replace(raw, participants=frozenset({"unknown"})))),
        (("turn",), (turn, trim, replace(raw, participants=frozenset()))),
        (("turn",), (turn, trim, replace(raw, split="holdout"))),
        (("turn",), (turn, trim, raw, raw)),
        (("walk", "walk"), ()),
    ],
)
def test_bad_request_preserves_previous_approval_without_reading(required, sources):
    current = policy
    calls = []
    gate = Admission(lambda: current, recording_identity(calls))
    approved = gate.approve(("walk",), "train", "development")
    current = replace(policy, sources=(walk, *sources))
    calls.clear()
    with pytest.raises(AdmissionError):
        gate.approve(required, "train", "development")
    assert calls == []
    assert gate.last_approved is approved


@pytest.mark.parametrize(
    "updated",
    [
        replace(policy, revision="v2"),
        replace(policy, sources=(walk, replace(raw, purposes=frozenset()), trim, turn)),
    ],
)
def test_policy_change_blocks_reuse_before_reading(updated):
    current = policy
    calls = []
    gate = Admission(lambda: current, recording_identity(calls))
    approved = gate.approve(("turn",), "train", "development")
    current = updated
    calls.clear()
    with pytest.raises(AdmissionError):
        gate.use(approved, calls.append)
    assert calls == []
    assert gate.last_approved is approved


def test_policy_change_during_identity_check_prevents_replacement():
    current = policy

    def changing(name):
        nonlocal current
        if name == "raw":
            current = replace(policy, revision="v2")
        return identify(name)

    gate = Admission(lambda: current, changing)
    approved = gate.approve(("walk",), "train", "development")
    with pytest.raises(AdmissionError, match="stale_policy"):
        gate.approve(("turn",), "train", "development")
    assert gate.last_approved is approved


def test_replaced_ancestor_blocks_reuse_before_processing():
    identities = {item.id: item.sha256 for item in policy.sources}
    gate = Admission(lambda: policy, identities.get)
    approved = gate.approve(("turn",), "train", "development")
    identities["raw"] = identify("changed")
    calls = []
    with pytest.raises(AdmissionError, match="stale_input"):
        gate.use(approved, calls.append)
    assert calls == []


def test_reader_cannot_substitute_bytes_after_identity_check():
    gate = Admission(lambda: policy, identify)
    approved = gate.approve(("walk",), "train", "development")
    with pytest.raises(AdmissionError, match="stale_input"):
        gate.use(approved, lambda _: b"changed")


def test_unavailable_policy_hides_provider_details():
    def unavailable():
        raise OSError("synthetic detail")

    with pytest.raises(AdmissionError, match="^unavailable_policy$"):
        Admission(unavailable, identify).approve(("walk",), "train", "development")


def test_review_inventory_cannot_be_relabelled_for_training():
    review = replace(raw, purposes=frozenset({"review"}))
    gate = Admission(lambda: replace(policy, sources=(review,)), identify)
    approved = gate.approve(("raw",), "review", "development")
    with pytest.raises(AdmissionError, match="unapproved_inventory"):
        gate.use(replace(approved, purpose="train"), str.encode)


def test_ancestor_changed_during_approval_preserves_last_inventory():
    identities = {item.id: item.sha256 for item in policy.sources}

    def changing(name):
        if name == "turn":
            identities["raw"] = identify("changed")
        return identities[name]

    gate = Admission(lambda: policy, changing)
    previous = gate.approve(("walk",), "train", "development")
    with pytest.raises(AdmissionError, match="stale_input"):
        gate.approve(("turn",), "train", "development")
    assert gate.last_approved is previous


def test_ancestor_changed_during_read_blocks_entire_result():
    identities = {item.id: item.sha256 for item in policy.sources}
    gate = Admission(lambda: policy, identities.get)
    approved = gate.approve(("walk", "turn"), "train", "development")

    def changing(name):
        if name == "walk":
            identities["raw"] = identify("changed")
        return name.encode()

    with pytest.raises(AdmissionError, match="stale_input"):
        gate.use(approved, changing)


@pytest.mark.parametrize("provider", ["policy", "identity", "reader"])
def test_runtime_failures_hide_provider_details(provider):
    def unavailable(*args):
        raise RuntimeError("synthetic-provider-detail")

    gate = Admission(
        unavailable if provider == "policy" else lambda: policy,
        unavailable if provider == "identity" else identify,
    )
    code = "unavailable_policy" if provider == "policy" else "unavailable_input"
    with pytest.raises(AdmissionError, match=f"^{code}$"):
        approved = gate.approve(("walk",), "train", "development")
        gate.use(approved, unavailable if provider == "reader" else str.encode)
