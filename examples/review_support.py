"""Ask about repeated trials on the same temporary timing review."""

import argparse
import asyncio
import json
import logging
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from decision import ROOT, _sample
from review_measurements import LAUNCH

from kinelab.context import MeasurementReview, ReviewConnection
from kinelab.regression import GroupedRun
from kinelab.review_mcp import serve
from kinelab.review_support import Grouping, SourceSupport


def sample(root):
    copytree(ROOT, root)
    groups = (("stop", "recording-a"), ("retry", "recording-a"), ("turn", "recording-b"))
    windows = json.dumps([window for window, _ in groups])
    motion = b"window,heel_drift_mm\nstop,3\nretry,3\nturn,3\n"
    (root / "motion.csv").write_bytes(motion)
    for name in ("receipt.json", "candidate.json"):
        path = root / name
        receipt = json.loads(path.read_text())
        dataset = receipt["dataset"]
        for key in ("plan", "inventory"):
            artifact = receipt[key]
            file = root / artifact["path"]
            data = (
                file.read_text()
                .replace('["stop"]', windows)
                .replace(dataset["sha256"], sha256(motion).hexdigest())
                .encode()
            )
            file.write_bytes(data)
            artifact.update(size=len(data), sha256=sha256(data).hexdigest())
        dataset.update(size=len(motion), sha256=sha256(motion).hexdigest())
        path.write_text(json.dumps(receipt))
    inputs = _sample(root, False, "movement", "Delay")
    approved = LAUNCH.format(revision="timing-groups-v1").replace('"delay", ', "").encode()
    launch = root / "launch.toml"
    launch.write_bytes(approved)
    grouping = Grouping(
        check_id="arrival",
        approved=groups,
        baseline=GroupedRun(**vars(inputs["baseline"]), groups=groups),
        candidate=GroupedRun(**vars(inputs["candidate"]), groups=groups),
    )
    binding = MeasurementReview(
        approved, "stop", Fraction(0), inputs, SourceSupport(grouping, lambda: grouping)
    )
    return launch, binding


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        path, binding = sample(Path(folder) / "example")
        if args.serve:
            logging.disable(logging.CRITICAL)
            asyncio.run(serve(path, measurements=binding))
        else:
            connection = ReviewConnection(path, measurements=binding)
            turn = connection.get_review()["turn_ref"]
            result = connection.inspect_support(turn_ref=turn, check_id="arrival")
            result.pop("turn_ref", None)
            if args.json:
                print(json.dumps(result))
            elif result["status"] == "ready":
                print(
                    f"Arrival: {result['paired_windows']} paired windows from {result['independent_recordings']} independent recordings."
                )
                print(result["limitation"], result["next_step"])
            else:
                print(result["next_step"])
            raise SystemExit(0 if result["status"] == "ready" else 2)
