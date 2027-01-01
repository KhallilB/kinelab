"""Run in a new, trusted directory for this synthetic example."""

import argparse
import asyncio
import json
import logging
import re
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from decision import ROOT
from resume_review import sample

from kinelab.authority import (
    AuthorityPolicy,
    Event,
    IntervalRule,
    IntervalTrace,
    Trace,
    check_authority,
)
from kinelab.citations import Claim, ClaimManifest, ReplayLinks, check_claims, check_replay
from kinelab.context import ReviewConnection
from kinelab.decision_record import DecisionHistory, Report, ReviewFacts, SharedDecision, text
from kinelab.observed_motion import Timebase
from kinelab.review_mcp import serve


def facts(inputs):
    event = Event(event_id="handoff", tick=8, owner="first", side="left", path=("stop",))
    clock = Timebase(numerator=1, denominator=60)
    rule = IntervalRule(interval_id="stop", events=(event,), limits=())
    observed = IntervalTrace(
        interval_id="stop", events=(event.model_copy(update={"tick": 9}),), series=()
    )
    policy = AuthorityPolicy(project="movement", timebase=clock, intervals=(rule,))
    trace = Trace(project="movement", timebase=clock, intervals=(observed,))
    cell = Claim(
        target="score",
        window="stop",
        metric="drift",
        unit="mm",
        cohort="demo",
        places=0,
        value="3",
    )
    scorecard = ClaimManifest(receipt="receipt.json", output_id="result", claims=(cell,))
    pins = {
        "approved_project": "movement",
        "receipt_sha256": "4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864",
    }
    return ReviewFacts(
        reference=sha256("".join(inputs["evidence"].receipt_digests).encode()).hexdigest(),
        checks=("delay", "arrival"),
        scorecard_receipt=pins["receipt_sha256"],
        scorecard=check_claims(scorecard, ROOT, **pins),
        replay=check_replay(scorecard, ROOT, **pins, replay=ReplayLinks()),
        events=check_authority(policy, trace),
        report=Report(revision="replay-v2", specified_outcomes=4, inferred_disagreements=2),
        study="pending",
    )


def run(args, root):
    launch, options = sample(root, args.case)
    binding = options["measurements"]
    connection = ReviewConnection(launch, measurements=binding)

    def authorize():
        if args.case == "denied":
            return None
        grant = facts(binding.inputs)
        if args.case == "field":
            return replace(grant, checks=("delay", "departure"))
        return grant

    history = DecisionHistory(Path.cwd(), authorize)
    ref = args.read or args.serve or args.share or args.revoke
    if ref is not None and not re.fullmatch("[0-9a-f]{64}", ref):
        raise ValueError
    if args.serve:
        asyncio.run(serve(launch, measurements=binding, decision=SharedDecision(history, ref)))
        return
    if args.revoke:
        (history.root / f"{ref}.shared").unlink()
        return
    if args.share:
        history.share(connection, ref)
        print("Shared for local reading.")
        return
    if args.read:
        shared = SharedDecision(history, ref)
        if args.import_history:
            shared.import_history(connection, args.import_history)
            print("Imported as read-only history.")
            return
        note = shared.read(connection)
        if note["status"] != "ready":
            raise ValueError
    else:
        note = history.draft(connection, reason="Required event changed.")
        if args.save:
            print(history.save(connection, note, choice=args.save))
            return
    print(json.dumps(note) if args.json else text(note))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", choices=["keep", "reject", "inconclusive"])
    for command in ("share", "serve", "read", "revoke"):
        group.add_argument("--" + command)
    parser.add_argument(
        "--case", choices=["complete", "stale", "denied", "field"], default="complete"
    )
    parser.add_argument("--import-history", type=Path)
    parser.add_argument("--json", action="store_true")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        try:
            run(parser.parse_args(), Path(folder) / "sample")
        except (ValueError, OSError):
            print(
                "Decision unavailable. Check access, evidence and open questions before retrying."
            )
            raise SystemExit(1) from None
