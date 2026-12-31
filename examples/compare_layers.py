"""Compare the two recorded layer clocks in the synthetic loop example."""

import argparse
import json
import tomllib
from hashlib import sha256
from pathlib import Path

from kinelab.layer_coverage import LayerClock, LayerPlan, compare_layers
from kinelab.mapping import replay_mapping
from kinelab.workspace import Workspace

PROFILE = b"""schema = "mapping-v1"
source_unit = "1"
target_unit = "1"
conversion = "identity"
timebase = {numerator = 1, denominator = 6}

[columns]
interval_id = "facing"
metric_id = "layer"
tick = "tick"
value = "frame"
unit = "unit"
"""


def recording(front, back):
    rows = ["facing,layer,tick,frame,unit"]
    for facing in ("left", "right"):
        for name, frames in (("front", front), ("back", back)):
            rows.extend(
                f"{facing},{name},{tick},{value},1" for tick, value in enumerate(frames)
            )
    return replay_mapping(
        PROFILE, "\n".join(rows).encode(), expected_sha256=sha256(PROFILE).hexdigest()
    )


def examples():
    plan = LayerPlan(
        hz=6,
        start=0,
        stop=12,
        facings=("left", "right"),
        layers=(
            LayerClock(name="front", frames=3, fps=3, offset=0),
            LayerClock(name="back", frames=4, fps=2, offset=0),
        ),
    )
    short = recording("001122", "000111")
    full = recording("001122001122", "000111222333")
    reset = recording("001122001122", "000111000111")
    return {
        "short": compare_layers(plan, short, short),
        "control": compare_layers(plan, full, full),
        "reset": compare_layers(plan, full, reset),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    path = Path(__file__).parent / "workspaces/layers.toml"
    project = Workspace.model_validate(tomllib.loads(path.read_text()))
    if project.project != "layers" or "wrap" not in {q.id for q in project.reviews}:
        raise SystemExit("Check the layers workspace and its wrap question.")
    cases = examples()
    if args.json:
        print(json.dumps({key: value.model_dump(mode="json") for key, value in cases.items()}))
    else:
        for key, value in cases.items():
            print(key, value.summary())
