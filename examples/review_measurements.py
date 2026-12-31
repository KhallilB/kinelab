"""Serve a temporary synthetic timing comparison to one local MCP client."""

import argparse
import asyncio
import logging
from fractions import Fraction
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from decision import ROOT, _sample

from kinelab.context import MeasurementReview
from kinelab.review_mcp import serve

LAUNCH = """schema = "review-launch-v2"
registry = "registry.toml"
project = "movement"
policy_version = "demo-v1"
selection = "stop"
permitted_reviews = ["stop"]
providers = ["coverage"]

[[reviews]]
id = "stop"
label = "How did the timings change?"
capability = "coverage"
latest = "{revision}"
[[reviews.evidence]]
revision = "{revision}"
sample = 8
unit = "frame"
completeness = "complete"
measurements = ["delay", "arrival"]
checks = ["coverage", "delay", "arrival"]

[reviews.evidence.coverage]
catalog = "comparisons.toml"
alias = "stop"
"""


async def run(root, missing):
    inputs = _sample(copytree(ROOT, root), missing, "movement", "Delay")
    launch = root / "launch.toml"
    revision = "timing-v1-missing" if missing else "timing-v1"
    approved = LAUNCH.format(revision=revision).encode()
    launch.write_bytes(approved)
    binding = MeasurementReview(approved, "stop", Fraction(0), inputs)
    await serve(launch, measurements=binding)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=("complete", "missing"), default="complete", nargs="?")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        asyncio.run(run(Path(folder) / "sample", parser.parse_args().case == "missing"))
