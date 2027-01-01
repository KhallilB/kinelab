"""Prepare a synthetic comparison separately, then approve its bytes for one stop review."""

import argparse
import asyncio
import json
import logging
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from investigate import sample

from kinelab.context import ReviewConnection
from kinelab.model_answer import ApprovedModel, ModelGrant
from kinelab.review_mcp import _serve
from kinelab.summary import _read


def file_version(path):
    try:
        stat = path.lstat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_ctime_ns


def run(args, root):
    if args.prepare:
        from model_review import review

        data = review(root).model_dump_json().encode()
        with args.prepare.open("xb") as output:
            output.write(data)
        print(sha256(data).hexdigest())
        return

    launch, binding, pending = sample(root / "session")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    pin = ModelGrant("reviewer", "movement", "stop", "timing-groups-v1", turn, args.approve, 0)
    path = args.report
    original = file_version(path)

    def revision():
        nonlocal original
        if file_version(path) != original:
            original = None
        return 0 if original else None

    model = ApprovedModel(
        connection,
        pin,
        lambda: pin,
        revision,
        lambda: _read(path.parent, path.name, 1024 * 1024)[0],
    )
    if args.serve:
        asyncio.run(_serve(connection, pending=pending, model=model))
        return
    result = {}
    for view in ("summary", "validation"):
        response = model.read(connection, turn_ref=turn, view=view)
        if response["status"] != "ready":
            raise ValueError
        response.pop("turn_ref")
        result[view] = response
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("report", type=Path, nargs="?")
    parser.add_argument("--prepare", type=Path)
    parser.add_argument("--approve", metavar="SHA256")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        if args.report or args.approve is not None or args.serve:
            parser.error("Run --prepare separately.")
    elif not args.report or not args.approve:
        parser.error("Supply the saved report and --approve SHA256.")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        try:
            run(args, Path(folder))
        except (ValueError, OSError, KeyError):
            parser.exit(1, "Check the new output path or the approved report and its digest.\n")
