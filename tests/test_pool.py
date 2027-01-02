import sqlite3
from dataclasses import replace
from hashlib import sha256

import pytest

from kinelab.admission import AdmissionError, Policy, Source
from kinelab.pool import FrozenPool, TrainingPool, Window
from kinelab.quality import Limit, QualityPlan, Reading, Visibility


def digest(name):
    return sha256(name.encode()).hexdigest()


def source(name, split="train", actor="a", parents=()):
    return Source(name, digest(name), frozenset({"train"}), frozenset({actor}), split, parents)


RAW = source("raw")
CLIP = source("clip", parents=("raw",))
HELD = source("held", "locked", "b")
POLICY = Policy("v1", frozenset({"a", "b"}), (RAW, CLIP, HELD))
GROUPS = {"raw": "capture", "clip": "capture", "held": "other"}
MINIMUMS = {"turn": 1}


def window(name="clip", start=0, family="turn"):
    limits = tuple(
        Limit(family=kind, unit=unit, direction="maximum", value=5)
        for kind, unit in (
            ("floor", "mm"),
            ("reprojection", "px"),
            ("recovery", "s"),
            ("clearance", "cm"),
        )
    )
    plan = QualityPlan(
        actors=("a",),
        start_frame=start,
        end_frame=start + 10,
        max_hidden_frames=1,
        limits=limits,
    )
    return Window(
        source=name,
        family=family,
        plan=plan,
        visibility=(
            Visibility(actor="a", start_frame=start, end_frame=start + 10, visible=True),
        ),
        readings=tuple(
            Reading(actor="a", family=item.family, unit=item.unit, value=1) for item in limits
        ),
    )


def test_approved_pool_round_trips_and_pins_identity(tmp_path):
    policy = POLICY
    pool = TrainingPool(
        lambda: policy,
        lambda name: next(item.sha256 for item in policy.sources if item.id == name),
    )
    original = pool.freeze(GROUPS, (window(),), MINIMUMS).inventory
    path = tmp_path / "pool.json"
    path.write_text(original.model_dump_json())
    assert FrozenPool.model_validate_json(path.read_bytes()) == original
    assert original.purpose == "train"
    assert original.windows[0].plan.actors == ("a",)
    changed = pool.freeze(GROUPS, (window(start=1),), MINIMUMS).inventory
    assert changed.fingerprint != original.fingerprint
    for altered in (
        (replace(RAW, sha256=digest("new")), CLIP, HELD),
        (RAW, CLIP, replace(HELD, split="validation")),
    ):
        policy = replace(POLICY, sources=altered)
        assert (
            pool.freeze(GROUPS, (window(),), MINIMUMS).inventory.fingerprint
            != original.fingerprint
        )


@pytest.mark.parametrize(
    "sources,groups",
    [
        ((RAW, CLIP, replace(HELD, sha256=RAW.sha256)), GROUPS),
        ((RAW, CLIP, replace(HELD, participants=RAW.participants)), GROUPS),
        ((RAW, CLIP, HELD), GROUPS | {"held": "capture"}),
        ((RAW, CLIP, replace(HELD, parents=("raw",))), GROUPS),
        ((RAW, replace(CLIP, parents=("raw", "held")), HELD), GROUPS),
        ((replace(RAW, purposes=frozenset({"review"})), CLIP, HELD), GROUPS),
        ((RAW, CLIP, HELD), {"clip": "capture", "raw": "capture"}),
    ],
)
def test_conflicts_block_all_reads_and_preserve_prior_pool(sources, groups):
    policy = POLICY
    reads = []

    def identify(name):
        reads.append(name)
        return digest(name)

    pool = TrainingPool(lambda: policy, identify)
    approved = pool.freeze(GROUPS, (window(),), MINIMUMS).inventory
    reads.clear()
    policy = replace(POLICY, sources=sources)
    with pytest.raises(AdmissionError):
        pool.freeze(groups, (window(),), MINIMUMS)
    assert reads == []
    assert pool.last_approved is approved


def test_distinct_family_shortages_and_exclusions_before_mining():
    alias = replace(CLIP, id="alias")
    policy = replace(POLICY, sources=(*POLICY.sources, alias))
    reads = []
    pool = TrainingPool(lambda: policy, reads.append)
    blocked = window(start=30).model_copy(update={"readings": ()})
    result = pool.freeze(
        GROUPS | {"alias": "capture"},
        (window(), window("alias"), blocked),
        {"turn": 2, "walk": 3},
    )
    turn, walk = result.families
    assert (turn.usable, turn.duplicates, turn.quality_excluded, turn.shortage) == (1, 1, 1, 1)
    assert walk.shortage == 3
    assert result.inventory is pool.last_approved is None
    assert reads == []


def test_stale_ancestor_digest_never_replaces_inventory():
    identities = {item.id: item.sha256 for item in POLICY.sources}
    pool = TrainingPool(lambda: POLICY, identities.get)
    previous = pool.freeze(GROUPS, (window(),), MINIMUMS).inventory
    identities["raw"] = digest("changed")
    with pytest.raises(AdmissionError, match="stale_input"):
        pool.freeze(GROUPS, (window(),), MINIMUMS)
    assert pool.last_approved is previous


def test_failed_policy_provider_cannot_expose_source_details():
    def unavailable():
        raise OSError("synthetic detail")

    with pytest.raises(AdmissionError, match="^unavailable_policy$"):
        TrainingPool(unavailable, digest).freeze(GROUPS, (window(),), MINIMUMS)


def test_missing_subject_blocks_before_reading_a_mixed_batch():
    source_pair = replace(CLIP, participants=POLICY.participants)
    current = replace(POLICY, sources=(RAW, source_pair))
    reads = []
    pool = TrainingPool(lambda: current, reads.append)
    with pytest.raises(AdmissionError, match="participant_mismatch"):
        pool.freeze({"raw": "capture", "clip": "capture"}, (window("raw"), window()), MINIMUMS)
    assert reads == []


def test_properly_isolated_held_out_sources_are_never_read():
    reads = []

    def record(name):
        reads.append(name)
        return digest(name)

    pool = TrainingPool(lambda: POLICY, record)
    first = pool.freeze(GROUPS, (window(),), MINIMUMS)
    assert set(reads) == {"clip", "raw"}
    shortage = pool.freeze(GROUPS, (window(),), {"turn": 2})
    assert shortage.inventory is None
    assert pool.last_approved is first.inventory


@pytest.mark.parametrize(
    "ancestor, code",
    [
        (replace(RAW, purposes=frozenset({"review"})), "restricted_purpose"),
        (replace(RAW, parents=("clip",)), "cyclic_provenance"),
    ],
)
@pytest.mark.parametrize(
    "names, minimum",
    [
        (("clip",), 2),
        (("sibling", "clip"), 1),
        (("clip", "sibling"), 1),
    ],
)
def test_all_ancestry_checked_before_shortage_or_deduplication(ancestor, code, names, minimum):
    policy = replace(POLICY, sources=(ancestor, CLIP, HELD, source("sibling")))
    reads = []

    def identify(name):
        reads.append(name)
        return digest(name)

    pool = TrainingPool(lambda: policy, identify)
    with pytest.raises(AdmissionError, match=code):
        pool.freeze(
            GROUPS | {"sibling": "capture"},
            tuple(window(name) for name in names),
            {"turn": minimum},
        )
    assert reads == []
    assert pool.last_approved is None


@pytest.mark.parametrize(
    "provider, code",
    [
        ("policy", "unavailable_policy"),
        ("identity", "unavailable_input"),
    ],
)
def test_provider_failures_hide_source_details(provider, code):
    def unavailable(*args):
        raise sqlite3.OperationalError("synthetic source id")

    pool = TrainingPool(
        unavailable if provider == "policy" else lambda: POLICY,
        unavailable if provider == "identity" else digest,
    )
    with pytest.raises(AdmissionError, match=f"^{code}$"):
        pool.freeze(GROUPS, (window(),), MINIMUMS)
