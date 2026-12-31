"""Reopen one synthetic request with a fresh host grant."""

import argparse
import asyncio
import json
import logging
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from decision import ROOT, _sample
from review_measurements import LAUNCH

from kinelab.context import MeasurementReview, ReviewConnection
from kinelab.decision_view import DecisionRow
from kinelab.review_brief import Resume, ReviewRequest
from kinelab.review_mcp import serve

CATALOGS = {
    "complete": "750b7f1ee4ffdf483981bd14e2e072406cdce4a027047a8ee94ec1356330d6fc",
    "missing": "ecd3b4e7f1c652ddaffd4ae6ab63d78bdbca6dfd1875018a7d88db24bc7705ce",
}


def sample(root, case):
    missing = case == "missing"
    project = "other" if case == "project" else "movement"
    inputs = _sample(copytree(ROOT, root), missing, project, "Delay")
    revision = "timing-v1-missing" if missing else "timing-v1"
    approved = LAUNCH.format(revision=revision)
    launch = root / "launch.toml"
    current = approved.replace('"movement"', f'"{project}"')
    if case == "policy":
        registry = root / "registry.toml"
        registry.write_text(registry.read_text().replace("demo-v1", "demo-v2"))
        current = current.replace("demo-v1", "demo-v2")
    if case == "stale":
        export = root / "stop-02-export"
        export.write_bytes(export.read_bytes() + b" ")
    launch.write_text(current)
    binding = MeasurementReview(current.encode(), "stop", Fraction(0), inputs)
    request = ReviewRequest(
        role="reviewer",
        question="Why did the arrival time change?",
        check_id="arrival",
        window_id="stop",
        unit="min",
        preferred="higher",
        launch_sha256=sha256(approved.encode()).hexdigest(),
        catalog_sha256=CATALOGS["missing" if missing else "complete"],
    )
    grant = None if case == "denied" else ("reviewer", request)
    resume = Resume(request, lambda: grant, supported=case != "unsupported")
    return launch, {"measurements": binding, "resume": resume}


def read(launch, options, history, question):
    connection = ReviewConnection(launch, **options)
    review = connection.get_review()
    if review["status"] != "ready":
        return review
    turn = review.pop("turn_ref")
    brief = review["brief"]
    if history:
        return brief | {"actions": []}
    if question:
        request = replace(options["resume"].request, question=question)
        return brief | {
            "request_id": request.request_id,
            "question": request.question,
            "actions": [],
        }
    facts = connection.inspect_check(turn_ref=turn, check_id=review["checks"][0])
    if "row" not in facts:
        return facts
    facts.pop("turn_ref")
    return {"review": review, "facts": facts}


def text(data):
    if "code" in data:
        return f"{data['code']} · {data['next_step']}"
    brief = data["review"]["brief"] if "review" in data else data
    lines = [
        f"Request {brief['request_id']}",
        f"{brief['project']} · {brief['selection']} · {brief['role']} · {brief['policy_version']}",
        f"Reviewer asks · {brief['question']}",
        f"Agent check · {brief['agent_check']}",
        f"{brief['clock']} Evidence {brief['revision']}. Recording revision unknown.",
        brief["blocker"],
        brief["human_follow_up"],
        "Actions · " + (", ".join(brief["actions"]) or "none"),
    ]
    if "facts" in data:
        facts = data["facts"]
        row = DecisionRow(**facts["row"], label=facts["check_id"])
        lines.extend(
            [
                f"Baseline {row.display(row.baseline)}. Candidate {row.display(row.candidate)}.",
                f"Difference {row.difference()} · {row.change}"
                if row.delta is not None
                else "Difference unavailable.",
                facts["limitation"],
                facts["next_step"],
            ]
        )
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "--case",
        choices=[*CATALOGS, "denied", "unsupported", "stale", "policy", "project"],
        default="complete",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--history", action="store_true")
    mode.add_argument("--question")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.question is not None and not (
        args.question.strip() and args.question.isprintable() and len(args.question) <= 120
    ):
        parser.error("Use a short, display-safe question.")
    with TemporaryDirectory() as folder:
        launch, options = sample(Path(folder) / "sample", args.case)
        if args.serve:
            logging.disable(logging.CRITICAL)
            asyncio.run(serve(launch, **options))
        else:
            result = read(launch, options, args.history, args.question)
            print(json.dumps(result) if args.json else text(result))
            raise SystemExit(2 if "code" in result else 0)
