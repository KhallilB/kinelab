"""Start one synthetic sample explicitly, then inspect it from fresh processes."""

import argparse
import asyncio
import json
import logging
from hashlib import sha256
from pathlib import Path

from kinelab.admission import Policy, Source
from kinelab.context import ReviewConnection
from kinelab.execution import ExecutionError
from kinelab.job_status import JobReview, job_status
from kinelab.preview import ExperimentPreview
from kinelab.projects import Selection
from kinelab.recovery import recover_sample
from kinelab.review_mcp import serve
from kinelab.snapshot import capture

MOTION = b"synthetic motion\n"
REGISTRY = b"""schema = "projects-v1"
[projects.synthetic]
root = "."
policy_version = "demo-v1"
capabilities = ["coverage"]
"""
LAUNCH = b"""schema = "review-launch-v1"
registry = "projects.toml"
project = "synthetic"
policy_version = "demo-v1"
selection = "measurement"
permitted_reviews = ["measurement"]
providers = ["coverage"]
[[reviews]]
id = "measurement"
label = "Was the sample measurement saved?"
capability = "coverage"
latest = "sample"
[[reviews.evidence]]
revision = "sample"
sample = 0
unit = "frame"
completeness = "incomplete"
measurements = []
checks = ["coverage"]
"""


def sample(root: Path, *, start: bool = False) -> JobReview:
    if start:
        root.mkdir(mode=0o700)
        (root / "projects.toml").write_bytes(REGISTRY)
        (root / "launch.toml").write_bytes(LAUNCH)
        (root / "synthetic-motion").write_bytes(MOTION)
        (root / "receipts").mkdir()
    for name, approved in (("launch.toml", LAUNCH), ("projects.toml", REGISTRY)):
        if capture(root, name).sha256 != sha256(approved).hexdigest():
            raise ValueError("changed_sample")
    people = frozenset({"sample"})
    source = Source(
        "synthetic-motion",
        sha256(MOTION).hexdigest(),
        frozenset({"synthetic-measurement"}),
        people,
        "test",
        (),
    )
    service = ExperimentPreview(
        lambda: Selection("synthetic", "coverage", root, "demo-v1"),
        lambda selected: Policy("demo-v1", people, (source,)),
        lambda selected, name: capture(selected.root, name).sha256,
    )
    plan = service.preview()
    job = JobReview(
        LAUNCH,
        service,
        plan,
        root / "receipts",
        "sample",
        lambda key: key == plan.fingerprint,
        lambda: "completed",
    )
    if start:
        recover_sample(
            service,
            plan,
            store=job.store,
            job_id=job.job_id,
            is_approved=job.is_approved,
            host_state=lambda: "ready",
        )
    return job


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--start", action="store_true", help="Run once in a new directory")
    mode.add_argument("--serve", action="store_true", help="Serve read-only status over stdio")
    mode.add_argument("--json", action="store_true", help="Print only the status object")
    args = parser.parse_args()
    try:
        root = args.directory.resolve()
        job = sample(root, start=args.start)
        launch = root / "launch.toml"
        if args.serve:
            logging.disable(logging.CRITICAL)
            asyncio.run(serve(launch, job=job))
            return 0
        result = job_status(ReviewConnection(launch), job)
    except (OSError, ValueError, ExecutionError):
        if args.serve:
            return 1
        result = {
            "status": "unavailable",
            "next_step": "Check the original sample directory before starting any work.",
        }
    if args.json:
        print(json.dumps(result))
    else:
        if result["status"] == "ready":
            print(f"Request {result['request_ref']} is {result['state']}.")
            print(f"Last confirmed step: {result['last_confirmed']}")
            print(f"Receipt: {result['receipt'] or 'unconfirmed'}")
            print(f"Cancellation: {result['cancel_by'] or 'unavailable'}")
        print(result["next_step"])
    return int(result["status"] != "ready")


if __name__ == "__main__":
    raise SystemExit(main())
