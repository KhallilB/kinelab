"""Synthetic operator demo. Give the chat client tools only, without shell or file access."""

import argparse
import asyncio
import json
import logging
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from job_status import LAUNCH, MOTION, REGISTRY, sample

from kinelab.action_tools import ActionSession, ApprovedAction
from kinelab.context import ReviewConnection
from kinelab.review_mcp import serve
from kinelab.summary import _read

GRANT_SECONDS = 300


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate_field")
    return fields


def initialize(root):
    root.mkdir(mode=0o700)
    (root / "launch.toml").write_bytes(LAUNCH)
    (root / "projects.toml").write_bytes(REGISTRY)
    (root / "synthetic-motion").write_bytes(MOTION)
    (root / "receipts").mkdir()


def sample_action(root):
    job = replace(sample(root), host_state=lambda: "ready")

    def granted(ref):
        data, _ = _read(root, "operator.json", 1024)
        record = json.loads(data, object_pairs_hook=_unique_fields)
        if not isinstance(record, dict) or record.keys() != {"request_ref", "expires"}:
            return False
        expires = record["expires"]
        now = time()
        return (
            record["request_ref"] == ref
            and type(expires) in (int, float)
            and now < expires <= now + GRANT_SECONDS
        )

    return ApprovedAction(job, "reviewer", lambda: "reviewer", granted)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init", action="store_true")
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--approve", metavar="REF")
    args = parser.parse_args()
    root = args.directory.resolve()
    if args.init:
        initialize(root)
    action = sample_action(root)
    launch = root / "launch.toml"
    if args.serve:
        logging.disable(logging.CRITICAL)
        asyncio.run(serve(launch, action=action))
        return
    connection = ReviewConnection(launch)
    preview = ActionSession(connection, action).preview(connection.get_review()["turn_ref"])
    if preview["status"] != "ready":
        raise ValueError
    if args.approve is not None:
        if args.approve != preview["request_ref"]:
            raise ValueError
        preview = {"request_ref": args.approve, "expires": time() + GRANT_SECONDS}
        with TemporaryDirectory(dir=root) as folder:
            grant = Path(folder) / "grant"
            grant.write_text(json.dumps(preview))
            grant.replace(root / "operator.json")
    print(json.dumps(preview))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError):
        raise SystemExit(
            "Check the original sample directory, inputs and request reference."
        ) from None
