"""Resume a synthetic least-squares fit after its first published step."""

import json
from hashlib import sha256
from pathlib import Path
from statistics import linear_regression, mean
from tempfile import TemporaryDirectory

from kinelab.admission import Policy, Source
from kinelab.pool import TrainingPool, Window
from kinelab.quality import Limit, QualityPlan, Reading, Visibility
from kinelab.training_run import Recipe, Step, inspect_checkpoint, train_step


def fit(recipe, previous, examples):
    seen = int(previous.state.optimizer[0]) if previous else recipe.width - 1
    values = [float(value) for value in examples[0].split()][: seen + 1]
    frames = range(len(values))
    slope, intercept = linear_regression(frames, values)
    loss = mean((slope * x + intercept - y) ** 2 for x, y in zip(frames, values, strict=True))
    return Step(weights=(slope, intercept), optimizer=(float(len(values)),), loss=loss)


def sample():
    data = b"0 2 3 7"
    digest = sha256(data).hexdigest()
    people = frozenset({"actor"})
    source = Source("clip", digest, frozenset({"train"}), people, "train", ())
    policy = Policy("v1", people, (source,))
    limits = tuple(
        Limit(family=name, unit=unit, direction="maximum", value=5)
        for name, unit in (
            ("floor", "mm"),
            ("reprojection", "px"),
            ("recovery", "s"),
            ("clearance", "cm"),
        )
    )
    window = Window(
        source="clip",
        family="walk",
        plan=QualityPlan(
            actors=("actor",), start_frame=0, end_frame=4, max_hidden_frames=0, limits=limits
        ),
        visibility=(Visibility(actor="actor", start_frame=0, end_frame=4, visible=True),),
        readings=tuple(
            Reading(actor="actor", family=item.family, unit=item.unit, value=1)
            for item in limits
        ),
    )
    pool = TrainingPool(lambda: policy, lambda _: digest)
    inventory = pool.freeze({"clip": "take"}, (window,), {"walk": 1}).inventory
    recipe = Recipe(
        run_id="sample",
        pool=inventory,
        model="line-v1",
        optimizer="least-squares-v1",
        seed=0,
        device="cpu",
        width=2,
        lookahead=0,
        endpoint="drop",
        budget=3,
    )
    return recipe, {
        "current_policy": lambda: policy,
        "identify": lambda _: digest,
        "is_approved": lambda key: key == recipe.fingerprint,
        "reader": lambda _: data,
        "trainer": fit,
    }


def main(root):
    recipe, options = sample()
    control = root / "control"
    control.mkdir()
    expected = None
    for _ in range(recipe.budget):
        expected = train_step(control, recipe, previous=expected, **options)
    first = train_step(root, recipe, previous=None, **options)
    saved = inspect_checkpoint(root, first)
    pin = first
    for _ in range(saved.next_step, recipe.budget + 1):
        pin = train_step(root, recipe, previous=pin, **options)
    result = inspect_checkpoint(root, pin)
    if pin != expected:
        raise RuntimeError("resume_mismatch")
    print(
        json.dumps(
            {
                "resumed_at": saved.next_step,
                "steps": pin.step,
                "losses": result.losses,
                "model_revision": result.model_revision,
                "matched": True,
            }
        )
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        main(Path(folder))
