"""Print the plan for a synthetic experiment using temporary sample inputs."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from kinelab.admission import Policy, Source
from kinelab.execution import execute_sample
from kinelab.preview import ExperimentPreview
from kinelab.projects import Selection, resolve_project
from kinelab.publication import open_receipt
from kinelab.receipt import resolve_receipt
from kinelab.recovery import recover_sample
from kinelab.snapshot import capture

MOTION_SHA256 = "e4094b4cdfabb8786d8c9a555d9ca85bbecd8e003f4b27b5868496d56bf2cd4c"


def main() -> None:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run-sample", action="store_true", help="Measure the temporary sample")
    mode.add_argument(
        "--retry-sample", action="store_true", help="Reopen one temporary job twice"
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="kinelab-preview-") as directory:
        registry = Path(directory) / "projects.toml"
        registry.write_text(
            """schema = "projects-v1"
[projects.synthetic]
root = "."
policy_version = "demo-v1"
capabilities = ["coverage"]
""",
            encoding="utf-8",
        )
        registry.with_name("synthetic-motion").write_bytes(b"synthetic motion\n")
        participants = frozenset({"synthetic-participant"})
        source = Source(
            id="synthetic-motion",
            sha256=MOTION_SHA256,
            purposes=frozenset({"synthetic-measurement"}),
            participants=participants,
            split="test",
            parents=(),
        )
        policy = Policy("demo-v1", participants, (source,))

        def select() -> Selection:
            return resolve_project(registry, {"project": "synthetic", "capability": "coverage"})

        service = ExperimentPreview(
            select,
            lambda selection: policy,
            lambda selection, name: capture(selection.root, name).sha256,
        )
        plan = service.preview()
        if not (args.run_sample or args.retry_sample):
            print(json.dumps(asdict(plan), sort_keys=True))
            return

        root = select().root
        store = root / "receipts"
        store.mkdir()

        def approved(key):
            return key == plan.fingerprint

        details = {}
        if args.retry_sample:

            def check_job():
                return recover_sample(
                    service,
                    plan,
                    is_approved=approved,
                    store=store,
                    job_id="example",
                    host_state=lambda: "ready",
                )

            first, retry = check_job(), check_job()
            if first.state != "verified" or retry != first:
                raise RuntimeError("unconfirmed")
            run = retry.run_id
            details["same_run"] = True
        else:
            run = execute_sample(service, plan, is_approved=approved, store=store)
        receipt = open_receipt(store, run, approved_project="synthetic")
        resolve_receipt(receipt, root, approved_project="synthetic")
        count = int((root / receipt.outputs[0].path).read_bytes())
        print(json.dumps({"bytes": count, "status": "verified", **details}))


if __name__ == "__main__":
    main()
