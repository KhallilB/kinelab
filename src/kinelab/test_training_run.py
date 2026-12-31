import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

from kinelab.admission import Policy, Source
from kinelab.execution import WriterBusy, _writer
from kinelab.pool import TrainingPool
from kinelab.training_run import Recipe, Step, TrainingError, inspect_checkpoint, train_step


@pytest.fixture
def host(tmp_path):

    data = b"2 4 6"
    source = Source(
        "clip", sha256(data).hexdigest(), frozenset({"train"}), frozenset({"a"}), "train", ()
    )
    policy = Policy("v1", source.participants, (source,))
    window = run_path(str(Path(__file__).with_name("test_pool.py")))["window"]()
    pool = TrainingPool(lambda: policy, lambda _: source.sha256)
    inventory = pool.freeze({"clip": "take"}, (window,), {"turn": 1}).inventory
    recipe = Recipe(
        run_id="one",
        pool=inventory,
        model="constant-v1",
        optimizer="sgd-v1",
        seed=4,
        device="cpu",
        width=2,
        lookahead=0,
        endpoint="drop",
        budget=3,
    )
    events = []

    def reader(name):
        events.append("read")
        return data

    def trainer(recipe, previous, examples):
        events.append("train")
        weight = previous.state.weights[0] if previous else 0.0
        velocity = previous.state.optimizer[0] if previous else 0.0
        target = float(examples[0].split()[len(previous.losses) if previous else 0])
        delta = target - weight
        velocity = velocity / 2 + delta / 4
        return Step(weights=(weight + velocity,), optimizer=(velocity,), loss=delta**2)

    options = {
        "current_policy": lambda: policy,
        "identify": lambda _: source.sha256,
        "is_approved": lambda key: key == recipe.fingerprint,
        "reader": reader,
        "trainer": trainer,
    }
    return recipe, options, events, policy


def test_restart_matches_uninterrupted_lineage_and_replay_never_trains(tmp_path, host):

    recipe, options, events, _ = host
    control = tmp_path / "control"
    control.mkdir()
    ref = None
    for _ in range(3):
        ref = train_step(control, recipe, previous=ref, **options)
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    saved = inspect_checkpoint(tmp_path, first)
    assert saved.next_step == 2 and saved.recipe == recipe
    assert not events
    second = train_step(tmp_path, recipe, previous=first, **options)
    assert inspect_checkpoint(tmp_path, second).parent == first.digest
    last = train_step(tmp_path, recipe, previous=second, **options)
    assert last == ref
    final = inspect_checkpoint(tmp_path, last)
    assert final.losses == (4.0, 12.25, 19.140625)
    assert final.next_step is None
    with pytest.raises(TrainingError, match="budget"):
        train_step(tmp_path, recipe, previous=last, **options)
    assert events == ["read", "train"] * 2


@pytest.mark.parametrize(
    "field",
    [
        "mask",
        "source",
        "model",
        "width",
        "lookahead",
        "endpoint",
        "split",
        "optimizer",
        "seed",
        "device",
        "budget",
        "run_id",
    ],
)
def test_changed_recipe_never_reads_examples_or_replaces_checkpoint(tmp_path, host, field):

    recipe, options, events, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    original = inspect_checkpoint(tmp_path, first)
    events.clear()
    values = recipe.model_dump(mode="json")
    if field == "mask":
        values["pool"]["windows"][0]["visibility"][0]["visible"] = False
    elif field in ("source", "split"):
        values["pool"]["catalog"][0]["digest" if field == "source" else "split"] = (
            "a" * 64 if field == "source" else "validation"
        )
    else:
        values[field] = values[field] + 1 if type(values[field]) is int else "other"
    changed = type(recipe).model_validate_json(json.dumps(values))
    options["is_approved"] = lambda key: key == changed.fingerprint
    options["identify"] = lambda _: pytest.fail("read source for changed recipe")
    with pytest.raises(TrainingError, match="restart"):
        train_step(tmp_path, changed, previous=first, **options)
    assert events == []
    assert inspect_checkpoint(tmp_path, first) == original


def test_revoked_source_stops_before_reading_checkpoint(tmp_path, host, monkeypatch):

    recipe, options, events, policy = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    changed = replace(policy.sources[0], split="validation")
    options["current_policy"] = lambda: replace(policy, sources=(changed,))
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("read checkpoint"))
    with pytest.raises(TrainingError, match="restart"):
        train_step(tmp_path, recipe, previous=first, **options)
    assert events == []


@pytest.mark.parametrize("change", ["tamper", "missing_first", "dangling", "retry"])
def test_no_training_when_prior_or_next_checkpoint_is_ambiguous(tmp_path, host, change):

    recipe, options, events, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    previous = first
    if change == "tamper":
        (tmp_path / "step-1.json").write_bytes(b"{}")
    elif change == "dangling":
        (tmp_path / "step-2.json").symlink_to("missing")
    else:
        train_step(tmp_path, recipe, previous=first, **options)
        if change == "missing_first":
            (tmp_path / "step-1.json").unlink()
            previous = None
    events.clear()
    with pytest.raises(TrainingError):
        train_step(tmp_path, recipe, previous=previous, **options)
    assert events == []


def test_simultaneous_writer_cannot_launch_or_commit(tmp_path, host):

    recipe, options, events, _ = host
    with _writer(tmp_path), pytest.raises(WriterBusy):
        train_step(tmp_path, recipe, previous=None, **options)
    assert not events and not list(tmp_path.iterdir())


def test_revoked_approval_after_training_never_publishes(tmp_path, host):

    recipe, options, events, _ = host
    options["is_approved"] = lambda _: "train" not in events
    with pytest.raises(TrainingError, match="restart"):
        train_step(tmp_path, recipe, previous=None, **options)
    assert events == ["read", "train"] and not list(tmp_path.glob("step-*.json"))


def test_changed_parent_bytes_block_next_step(tmp_path, host):
    recipe, options, events, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    second = train_step(tmp_path, recipe, previous=first, **options)
    (tmp_path / "step-1.json").write_bytes(b"changed")
    events.clear()
    with pytest.raises(TrainingError, match="restart"):
        train_step(tmp_path, recipe, previous=second, **options)
    assert events == []


def test_substituted_reader_bytes_require_restart_and_preserve_checkpoint(tmp_path, host):
    recipe, options, events, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    options["reader"] = lambda _: b"replaced"
    with pytest.raises(TrainingError, match="restart"):
        train_step(tmp_path, recipe, previous=first, **options)
    assert not events and inspect_checkpoint(tmp_path, first).next_step == 2


@pytest.mark.parametrize(
    ("revoke_at", "allowed"), [(1, []), (5, ["read"]), (7, ["read", "train"])]
)
def test_grant_revoked_by_input_provider_stops_next_effect(tmp_path, host, revoke_at, allowed):
    recipe, options, events, policy = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    checks = 0

    def identify(name):
        nonlocal checks
        checks += 1
        return policy.sources[0].sha256

    options["identify"] = identify
    options["is_approved"] = lambda key: checks < revoke_at
    with pytest.raises(TrainingError):
        train_step(tmp_path, recipe, previous=first, **options)
    assert events == allowed
    assert not (tmp_path / "step-2.json").exists()


def test_lost_trainer_result_never_repeats_unconfirmed_work(tmp_path, host):
    recipe, options, events, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    train = options["trainer"]

    def lose(*args):
        train(*args)
        raise RuntimeError("lost reply")

    options["trainer"] = lose
    for _ in range(4):
        with pytest.raises(TrainingError, match="reconcile"):
            train_step(tmp_path, recipe, previous=first, **options)
    assert events == ["read", "train"]
    assert inspect_checkpoint(tmp_path, first).next_step == 2
    assert not (tmp_path / "step-2.json").exists()


def test_parent_changed_by_trainer_prevents_publication(tmp_path, host):
    recipe, options, _, _ = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    train = options["trainer"]

    def change(*args):
        (tmp_path / "step-1.json").write_bytes(b"changed")
        return train(*args)

    options["trainer"] = change
    with pytest.raises(TrainingError):
        train_step(tmp_path, recipe, previous=first, **options)
    assert not (tmp_path / "step-2.json").exists()


def test_policy_revoked_during_reservation_prevents_launch(tmp_path, host):
    recipe, options, events, policy = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()

    def current():
        if (tmp_path / "attempt-2").exists():
            return replace(policy, revision="revoked")
        return policy

    options["current_policy"] = current
    with pytest.raises(TrainingError):
        train_step(tmp_path, recipe, previous=first, **options)
    assert events == ["read"]
    assert not (tmp_path / "step-2.json").exists()


@pytest.mark.parametrize("permission", ["policy", "grant"])
def test_access_revoked_during_parent_verification_blocks_publication(
    tmp_path, host, monkeypatch, permission
):
    recipe, options, events, policy = host
    first = train_step(tmp_path, recipe, previous=None, **options)
    events.clear()
    revoked = False

    def verify(root, reference):
        nonlocal revoked
        checkpoint = inspect_checkpoint(root, reference)
        if "train" in events:
            revoked = True
        return checkpoint

    monkeypatch.setattr("kinelab.training_run.inspect_checkpoint", verify)
    if permission == "policy":
        options["current_policy"] = lambda: (
            replace(policy, revision="revoked") if revoked else policy
        )
    else:
        options["is_approved"] = lambda key: not revoked
    with pytest.raises(TrainingError):
        train_step(tmp_path, recipe, previous=first, **options)
    assert events == ["read", "train"]
    assert not (tmp_path / "step-2.json").exists()
