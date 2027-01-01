"""Share one saved courier choice or start a temporary hand measurement review."""

import argparse
import asyncio
import json
import logging
import re
import secrets
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory

from character_choices import START, book, evidence

from kinelab.character_decisions import CharacterFollowUp
from kinelab.context import ReviewConnection
from kinelab.publication import _publish
from kinelab.review_mcp import _serve


def marker_version(grant):
    info = grant.lstat()
    if not S_ISREG(info.st_mode) or info.st_size != 129:
        raise ValueError
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns


def shared_reader(decisions, grant, recording):
    try:
        version = marker_version(grant)
        approved = grant.read_bytes()
        if not re.fullmatch(rb"[0-9a-f]{64} [0-9a-f]{64}", approved):
            return None
        reference, token = approved.decode("ascii").split()

        def permission():
            if (
                marker_version(grant) == version
                and grant.read_bytes() == approved
                and marker_version(grant) == version
            ):
                return int(token, 16)
            return None

        read = decisions.share(reference, permission)
        if read()[0].transition.citation.recording_id == recording:
            return read
    except (OSError, ValueError):
        return None


def connection(directory, selection, sample, revision):
    (directory / "projects.toml").write_text("""schema="projects-v1"
[projects.demo]
root="."
policy_version="v1"
capabilities=["coverage"]
""")
    launch = directory / "hand.toml"
    launch.write_text(f"""schema="review-launch-v1"
registry="projects.toml"
project="demo"
policy_version="v1"
selection="{selection}"
permitted_reviews=["{selection}"]
providers=["coverage"]

[[reviews]]
id="{selection}"
label="Check the courier hand movement in {selection}"
capability="coverage"
latest="{revision}"

[[reviews.evidence]]
revision="{revision}"
sample={sample}
unit="tick"
completeness="complete"
measurements=["hand-x"]
checks=["hand-movement"]
""")
    return ReviewConnection(launch)


def run(args):
    decisions = book(args.root, args.variant)
    selection = f"{decisions.scope}-{args.recording}"
    grant = args.root / f"{selection}.share"
    if args.revoke:
        grant.unlink(missing_ok=True)
        return {"status": "revoked"}
    if args.share is not None:
        item, _ = decisions.share(args.share, lambda: 1)()
        if item.transition.citation.recording_id != args.recording:
            raise ValueError
        payload = f"{item.reference} {secrets.token_hex(32)}".encode()
        _publish(grant, payload, conflict="already_shared")
        return {"status": "shared", "reference": item.reference}

    with TemporaryDirectory() as directory:
        hand = evidence(args.recording)
        source = decisions.source()
        review = connection(Path(directory), selection, hand["ticks"][1], source.draft)
        follow_up = CharacterFollowUp(
            review,
            args.variant,
            args.recording,
            source,
            decisions.source,
            hand,
            lambda: evidence(args.recording),
            shared_reader(decisions, grant, args.recording),
        )
        asyncio.run(_serve(review, follow_up=follow_up))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("variant", choices=("turn", "steady"))
    parser.add_argument("recording", choices=START)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--share", metavar="REFERENCE")
    action.add_argument("--revoke", action="store_true")
    action.add_argument(
        "--serve", action="store_true", help="Approve hand measurements for this session."
    )
    logging.disable(logging.CRITICAL)
    try:
        result = run(parser.parse_args())
        if result:
            print(json.dumps(result))
    except (OSError, ValueError):
        print(json.dumps({"code": "decision_unavailable"}))
        raise SystemExit(1) from None
