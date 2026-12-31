"""Advance one approved CPU training step or inspect an immutable checkpoint."""

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .admission import Admission, AdmissionError, Policy
from .execution import _writer
from .pairing import Digest, Identifier
from .pool import FrozenPool, _catalog, _provider
from .preview import _fingerprint, _require_approval
from .publication import _publish
from .snapshot import capture


class TrainingError(ValueError):
    pass


class _Record(BaseModel, strict=True, extra="forbid", frozen=True, hide_input_in_errors=True):
    pass


class Recipe(_Record):
    run_id: Identifier
    pool: FrozenPool
    model: Identifier
    optimizer: Identifier
    seed: int
    device: Identifier
    width: int = Field(gt=0)
    lookahead: int = Field(ge=0)
    endpoint: Identifier
    budget: int = Field(gt=0)

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.lookahead >= self.width:
            raise ValueError("invalid_lookahead")
        return self

    @property
    def split_fingerprint(self) -> str:
        return _fingerprint(
            [(item.source, item.group, item.split) for item in self.pool.catalog]
        )

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class Step(_Record):
    weights: tuple[FiniteFloat, ...] = Field(min_length=1)
    optimizer: tuple[FiniteFloat, ...]
    loss: FiniteFloat


class CheckpointRef(_Record):
    step: int = Field(gt=0)
    digest: Digest
    recipe_sha256: Digest


class Checkpoint(_Record):
    version: Literal["training-checkpoint-v1"]
    recipe: Recipe
    parent: Digest | None
    state: Step
    losses: tuple[FiniteFloat, ...]

    @property
    def model_revision(self) -> str:
        return _fingerprint((self.recipe.model, self.state.weights))

    @property
    def next_step(self) -> int | None:
        return len(self.losses) + 1 if len(self.losses) < self.recipe.budget else None


def inspect_checkpoint(root: Path, reference: CheckpointRef) -> Checkpoint:
    expected = reference.digest
    try:
        for step in range(reference.step, 0, -1):
            name = f"step-{step}.json"
            if capture(root, name).sha256 != expected:
                raise ValueError
            data = (root / name).read_bytes()
            if sha256(data).hexdigest() != expected:
                raise ValueError
            checkpoint = Checkpoint.model_validate_json(data)
            if (
                len(checkpoint.losses) != step
                or checkpoint.recipe.fingerprint != reference.recipe_sha256
            ):
                raise ValueError
            if step == reference.step:
                latest = checkpoint
            expected = checkpoint.parent
        if expected is not None:
            raise ValueError
        return latest
    except (OSError, ValueError):
        raise TrainingError("checkpoint_unavailable_restart_required") from None


def train_step(
    root: Path,
    recipe: Recipe,
    *,
    previous: CheckpointRef | None,
    current_policy: Callable[[], Policy],
    identify: Callable[[str], str],
    is_approved: Callable[[str], bool],
    reader: Callable[[str], bytes],
    trainer: Callable[[Recipe, Checkpoint | None, tuple[bytes, ...]], Step],
    cpu_slot: AbstractContextManager[None] | None = None,
) -> CheckpointRef:
    """The host dedicates one stable local directory to each run and retains its last pin."""
    if previous and previous.recipe_sha256 != recipe.fingerprint:
        raise TrainingError("recipe_changed_restart_required")
    pool = recipe.pool
    groups = {source.source: source.group for source in pool.catalog}
    names = tuple(dict.fromkeys(window.source for window in pool.windows))

    def policy() -> Policy:
        current = _provider("unavailable_policy", current_policy)
        if (
            not isinstance(current, Policy)
            or current.revision != pool.revision
            or tuple(_catalog(current, groups).values()) != pool.catalog
        ):
            raise TrainingError("changed_policy_restart_required")
        return current

    gate = Admission(policy, lambda name: _provider("unavailable_input", identify, name))

    def check_grant() -> None:
        try:
            _require_approval(recipe.fingerprint, is_approved)
        except ValueError:
            raise TrainingError("approval_changed_restart_required") from None

    def check_access() -> None:
        try:
            policy()
        except AdmissionError:
            raise TrainingError("changed_policy_restart_required") from None
        check_grant()

    def authorize():
        check_grant()
        try:
            inventory = gate.approve(names, "train", "train")
        except ValueError:
            raise TrainingError("approval_changed_restart_required") from None
        check_grant()
        return inventory

    def read(name: str) -> bytes:
        check_grant()
        return _provider("unavailable_input", reader, name)

    with cpu_slot if cpu_slot is not None else nullcontext(), _writer(root):
        inventory = authorize()
        saved = inspect_checkpoint(root, previous) if previous else None
        step = saved.next_step if saved else 1
        if step is None:
            raise TrainingError("budget_exhausted")
        path = root / f"step-{step}.json"
        marker = root / f"attempt-{step}"
        entries = {entry.name for entry in root.iterdir()}
        if marker.name in entries:
            raise TrainingError("attempt_unconfirmed_reconcile_required")
        expected = {f"step-{n}.json" for n in range(1, step)}
        if {name for name in entries if name.startswith("step-")} != expected:
            raise TrainingError("checkpoint_conflict_restart_required")
        try:
            examples = gate.use(inventory, read)
        except AdmissionError:
            raise TrainingError("input_changed_restart_required") from None
        authorize()
        # A crash after reservation consumes this step until the host reconciles it.
        _publish(
            marker,
            recipe.fingerprint.encode(),
            conflict="attempt_unconfirmed_reconcile_required",
        )
        check_access()
        try:
            state = _provider("trainer_unavailable", trainer, recipe, saved, examples)
        except AdmissionError:
            raise TrainingError("attempt_unconfirmed_reconcile_required") from None
        authorize()
        result = Checkpoint(
            version="training-checkpoint-v1",
            recipe=recipe,
            parent=previous.digest if previous else None,
            state=state,
            losses=(*saved.losses, state.loss) if saved else (state.loss,),
        )
        data = result.model_dump_json().encode()
        check_grant()
        if previous:
            inspect_checkpoint(root, previous)
        check_access()
        _publish(path, data, conflict="step_exists")
        return CheckpointRef(
            step=step, digest=sha256(data).hexdigest(), recipe_sha256=recipe.fingerprint
        )
