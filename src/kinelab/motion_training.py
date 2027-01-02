"""Host-confirmed single-frame regression on one approved movement."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from math import tanh
from pathlib import Path
from platform import python_version
from random import Random

import pydantic
from pydantic import BaseModel, FiniteFloat

from .admission import Policy
from .movement_library import MovementLibrary, Revision
from .pairing import Digest, Identifier
from .pool import TrainingPool, Window
from .preview import _require_approval
from .reconstruction import MotionHost, Reconstruction
from .training_run import CheckpointRef, Recipe, Step, inspect_checkpoint, train_step


class Evidence(BaseModel, strict=True, frozen=True, extra="forbid"):
    review: Revision
    reconstruction: Digest
    joint: Identifier
    dependencies: tuple[str, ...]


class StudyPlan(BaseModel, strict=True, frozen=True, extra="forbid"):
    recipe: Recipe
    evidence: Evidence


class JointPrediction(BaseModel, strict=True, frozen=True, extra="forbid"):
    plan: StudyPlan
    checkpoint_sha256: Digest
    model_revision: Digest
    value: FiniteFloat
    sample: Reconstruction | None = None


def _fit(x, z, recipe, previous):
    rng = Random(recipe.seed)
    a, b = previous.state.weights if previous else (rng.uniform(-1, 1), rng.uniform(-1, 1))
    hidden = tanh(a * x)
    error = b * hidden - z
    return Step(
        weights=(a - 0.05 * error * b * (1 - hidden**2) * x, b - 0.05 * error * hidden),
        optimizer=(),
        loss=error**2 / 2,
    )


@dataclass(frozen=True)
class MotionStudy:
    host: MotionHost
    library: MovementLibrary
    policy: Callable[[], Policy]
    read: Callable[[str], bytes]
    approved: Callable[[str], bool]

    def _identify(self, name):
        return sha256(self.read(name)).hexdigest()

    def freeze(
        self,
        review: Revision,
        window: Window,
        groups: dict[str, str],
        joint: str,
        *,
        seed: int,
        budget: int,
        run_id: str,
    ) -> StudyPlan:
        result = self.host.last
        if result is None:
            raise PermissionError("unavailable")
        actor = result.track.actor
        segment = review.segment
        media = result.track.media
        if (
            review not in self.library.dataset(subject_id=actor)
            or segment.start != media.reference
            or segment.stop != segment.start.frame + 1
            or window.source != segment.start.source_id
            or window.family != segment.code
            or window.plan.actors != (actor,)
            or window.plan.start_frame != segment.start.frame
            or window.plan.end_frame != segment.stop
            or joint not in result.pose.positions
        ):
            raise ValueError("movement_changed")
        pool = (
            TrainingPool(self.policy, self._identify)
            .freeze(groups, (window,), {window.family: 1})
            .inventory
        )
        if pool is None or not any(
            item.source == window.source and item.digest == media.source_sha256
            for item in pool.catalog
        ):
            raise ValueError("movement_unavailable")
        evidence = Evidence(
            review=review,
            joint=joint,
            reconstruction=sha256(result.model_dump_json().encode()).hexdigest(),
            dependencies=(*self.host.dependencies(), python_version(), pydantic.__version__),
        )
        if self.host.last is not result:
            raise ValueError("movement_changed")
        digest = sha256(evidence.model_dump_json().encode()).hexdigest()
        recipe = Recipe(
            run_id=run_id,
            pool=pool,
            model=f"x-z-tanh-v1-{digest}",
            optimizer="sgd-005-v1",
            seed=seed,
            device="cpu",
            width=1,
            lookahead=0,
            endpoint="drop",
            budget=budget,
        )
        return StudyPlan(recipe=recipe, evidence=evidence)

    def _current(self, plan):
        recipe = plan.recipe
        _require_approval(recipe.fingerprint, self.approved)
        (window,) = recipe.pool.windows
        current = self.freeze(
            plan.evidence.review,
            window,
            {i.source: i.group for i in recipe.pool.catalog},
            plan.evidence.joint,
            seed=recipe.seed,
            budget=recipe.budget,
            run_id=recipe.run_id,
        )
        if current != plan:
            raise ValueError("movement_changed")
        _require_approval(recipe.fingerprint, self.approved)
        result = self.host.last
        if (
            result is None
            or sha256(result.model_dump_json().encode()).hexdigest()
            != plan.evidence.reconstruction
        ):
            raise ValueError("movement_changed")
        return result.pose.positions[plan.evidence.joint]

    def advance(
        self, root: Path, plan: StudyPlan, previous: CheckpointRef | None, *, confirmed: bool
    ) -> CheckpointRef:
        if confirmed is not True:
            raise PermissionError("confirmation_required")

        def grant(key):
            self._current(plan)
            return key == plan.recipe.fingerprint

        def fit(recipe, saved, examples):
            x, _, z = self._current(plan)
            return _fit(x, z, recipe, saved)

        return train_step(
            root,
            plan.recipe,
            previous=previous,
            current_policy=self.policy,
            identify=self._identify,
            is_approved=grant,
            reader=self.read,
            trainer=fit,
        )

    def predict(self, root: Path, plan: StudyPlan, pin: CheckpointRef) -> JointPrediction:
        return self._predict(root, plan, pin, sample=None)

    def _predict(
        self,
        root: Path,
        plan: StudyPlan,
        pin: CheckpointRef,
        *,
        sample: Reconstruction | None = None,
    ) -> JointPrediction:
        self._current(plan)
        saved = inspect_checkpoint(root, pin)
        if saved.recipe != plan.recipe:
            raise ValueError("recipe_changed")
        x, _, _ = self._current(plan)
        if sample is not None:
            x = sample.pose.positions[plan.evidence.joint][0]
        a, b = saved.state.weights
        return JointPrediction(
            plan=plan,
            checkpoint_sha256=pin.digest,
            model_revision=saved.model_revision,
            value=b * tanh(a * x),
            sample=sample,
        )
