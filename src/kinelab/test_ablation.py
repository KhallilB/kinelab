import json
import subprocess
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.ablation import AblationPlan, Preprocessing, Split, ablate
from kinelab.admission import Admission, Policy, Source


@pytest.fixture
def experiment():
    data = {"first": b"a b", "second": b"x y\nz\n"}
    splits = tuple(
        Split(split=split, source=name, sha256=sha256(data[name]).hexdigest())
        for split, name in (("validation", "first"), ("test", "second"))
    )
    participants = frozenset({"synthetic"})
    policy = Policy(
        "v1",
        participants,
        tuple(
            Source(
                item.source,
                item.sha256,
                frozenset({"synthetic-measurement"}),
                participants,
                item.split,
                (),
            )
            for item in splits
        ),
    )
    plan = AblationPlan(
        project="demo",
        revision="v1",
        factor="keep_lf",
        splits=splits,
        baseline=Preprocessing(keep_spaces=True, keep_lf=True),
        removed=Preprocessing(keep_spaces=True, keep_lf=False),
    )
    gate = Admission(lambda: policy, lambda name: sha256(data[name]).hexdigest())
    return plan, {
        "admission": gate,
        "reader": data.__getitem__,
        "is_approved": lambda key: key == plan.fingerprint,
    }


def test_export_each_split_with_one_unchanged_metric(experiment):
    plan, kwargs = experiment
    receipts = ablate(plan, **kwargs)
    rows = [json.loads(item.model_dump_json()) for item in receipts]
    assert [
        (r["split"], r["baseline_bytes"], r["removed_bytes"], r["effect_bytes"]) for r in rows
    ] == [("validation", 3, 3, 0), ("test", 6, 4, -2)]
    assert all(r["plan_sha256"] == plan.fingerprint for r in rows)
    assert [r["source_sha256"] for r in rows] == [s.sha256 for s in plan.splits]
    assert all(r["factor"] == "keep_lf" for r in rows)
    assert rows[1]["removed_sha256"] == sha256(b"x yz").hexdigest()


def test_inherited_flags_and_rejected_second_change_do_not_contaminate_retry(
    experiment, monkeypatch
):
    plan, kwargs = experiment
    monkeypatch.setenv("EXPERIMENT_FLAGS", "--strip-spaces")
    monkeypatch.setenv("KEEP_SPACES", "0")
    launched = []
    start = subprocess.Popen

    def observe(*args, **options):
        assert options["env"] == {}
        folder = Path(options["cwd"])
        assert not list(folder.iterdir())
        launched.append(folder)
        return start(*args, **options)

    monkeypatch.setattr(subprocess, "Popen", observe)
    bad = plan.model_copy(update={"removed": Preprocessing(keep_spaces=False, keep_lf=False)})
    with pytest.raises(ValueError, match="invalid_attribution"):
        ablate(bad, **(kwargs | {"is_approved": lambda key: True}))
    assert not launched
    first = ablate(plan, **kwargs)
    assert first[1].removed_bytes == 4
    assert first == ablate(plan, **kwargs)
    assert len(set(launched)) == 8 and not any(folder.exists() for folder in launched)


@pytest.mark.parametrize("change", ["input", "approval"])
def test_changed_input_or_revocation_between_runs_stops_the_pair(
    experiment, monkeypatch, change
):
    plan, kwargs = experiment
    run = subprocess.run
    launches = []
    active = True
    data = {"first": b"a b", "second": b"x y\nz\n"}

    def interrupt(*args, **options):
        nonlocal active
        launches.append(1)
        result = run(*args, **options)
        if change == "input":
            data["first"] = b"other"
        else:
            active = False
        return result

    monkeypatch.setattr(subprocess, "run", interrupt)
    with pytest.raises(ValueError, match="stale_input|approval_required"):
        ablate(
            plan,
            admission=kwargs["admission"],
            reader=data.__getitem__,
            is_approved=lambda key: active,
        )
    assert len(launches) == 1


def test_same_revision_cannot_hide_changed_source_ownership(experiment, monkeypatch):
    plan, kwargs = experiment
    gate = kwargs["admission"]
    policy = gate._current()
    run = subprocess.run

    def switch(*args, **options):
        result = run(*args, **options)
        people = frozenset({"replacement"})
        changed = replace(
            policy,
            participants=people,
            sources=tuple(replace(s, participants=people) for s in policy.sources),
        )
        monkeypatch.setattr(gate, "_load_policy", lambda: changed)
        return result

    monkeypatch.setattr(subprocess, "run", switch)
    with pytest.raises(ValueError, match="stale_policy"):
        ablate(plan, **kwargs)


@pytest.mark.parametrize("field", ["source", "sha256"])
def test_repeated_input_cannot_stand_for_two_splits(experiment, field):
    plan, kwargs = experiment
    first, second = plan.splits
    duplicate = second.model_copy(update={field: getattr(first, field)})
    with pytest.raises(ValueError, match="duplicate_input"):
        ablate(plan.model_copy(update={"splits": (first, duplicate)}), **kwargs)


@pytest.mark.parametrize(
    ("name", "child", "error"),
    [
        ("first", 2, "restricted_purpose"),
        ("second", 4, "restricted_purpose"),
        ("second", 4, "stale_input"),
    ],
)
def test_recheck_every_split_before_releasing_receipts(
    experiment, monkeypatch, name, child, error
):
    plan, kwargs = experiment
    gate = kwargs["admission"]
    policy = gate._current()
    identify = gate._identify
    run = subprocess.run
    calls = 0

    def change(*args, **options):
        nonlocal calls
        result = run(*args, **options)
        calls += 1
        if calls == child:
            if error == "stale_input":
                monkeypatch.setattr(
                    gate, "_identify", lambda n: "0" * 64 if n == name else identify(n)
                )
            else:
                sources = tuple(
                    replace(s, purposes=frozenset()) if s.id == name else s
                    for s in policy.sources
                )
                monkeypatch.setattr(
                    gate, "_load_policy", lambda: replace(policy, sources=sources)
                )
        return result

    monkeypatch.setattr(subprocess, "run", change)
    with pytest.raises(ValueError, match=error):
        ablate(plan, **kwargs)
