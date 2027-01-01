"""Review two synthetic least-squares models in an isolated temporary store."""

import argparse
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from training_resume import sample

from kinelab.authority import AuthorityPolicy
from kinelab.model_review import Playback, ReviewPlan, Source, compare_models
from kinelab.observed_motion import Timebase
from kinelab.training_run import train_step


def predict(checkpoint, window):
    slope, intercept = checkpoint.state.weights
    # The synthetic signal advances two units per tick.
    tick = (mean(window) + (len(window) - 1) - 2 * checkpoint.recipe.lookahead) / 2
    return slope * tick + intercept


def review(root):
    recipe, options = sample()
    refs = []
    for name, width in (("kept", 2), ("candidate", 3)):
        store = root / name
        store.mkdir()
        current = recipe.model_copy(update={"width": width, "lookahead": width - 2})
        options["is_approved"] = current.fingerprint.__eq__
        refs.append(train_step(store, current, previous=None, **options))

    sources = []
    data = {}
    for i, split in enumerate(("development", "development", "validation", "validation")):
        name = f"take-{i}"
        truth = tuple(i + 2 * tick for tick in range(6))
        noise = 8 if split == "development" else -1
        data[name] = playback = Playback(
            recording=" ".join(map(str, truth)).encode(),
            perturbations=tuple(
                tuple(
                    value + noise if tick == spike else value
                    for tick, value in enumerate(truth)
                )
                for spike in (1, 2, 3)
            ),
        )
        sources.append(
            Source(
                source=name,
                group=name,
                split=split,
                recording_sha256=playback.recording_sha256,
                digest=playback.digest,
            )
        )
    plan = ReviewPlan(
        kept=refs[0],
        candidate=refs[1],
        sources=tuple(sources),
        control="mean",
        tolerance=0,
        minimum_support=2,
        authority=AuthorityPolicy(
            project="demo", timebase=Timebase(numerator=1, denominator=60), intervals=None
        ),
    )
    return compare_models(
        root, plan, is_approved=plan.fingerprint.__eq__, read=data.get, predict=predict
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        report = review(Path(folder))
        print(report.model_dump_json() if args.json else report.text())
