"""Preview one grouped timing question or inspect it over local stdio."""

import argparse
import asyncio
import json
import logging
from dataclasses import replace
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from compare_layers import examples as layer_examples
from inspect_neighbors import demo
from review_support import sample as grouped
from share_decision import facts

from kinelab.answer import AnswerInvestigation, answer_review, missing_frames
from kinelab.authority import AuthorityResult
from kinelab.context import ReviewConnection
from kinelab.decision_record import DecisionHistory, text
from kinelab.inspection_pack import contact_sheet, inspect_neighbors
from kinelab.review_mcp import _serve, serve


def sample(root):
    launch, binding = grouped(root)
    inputs = binding.inputs
    inputs["measures"] = tuple(
        m.model_copy(update={"minutes": False}) for m in inputs["measures"]
    )
    # The synthetic source packs and grant callbacks stay fixed for this session.
    pending = AnswerInvestigation(
        demo(launch, timing=True),
        demo(launch, timing=True, gap=True),
        selection=9,
        grant_revision=lambda: 0,
    )
    return launch, binding, pending


def preview(connection, pending):
    review = pending.question(connection)
    if review["status"] != "ready":
        raise ValueError
    turn = review.pop("turn_ref")
    offer = pending.cite(connection, turn)
    if offer["status"] != "ready":
        raise ValueError
    data = {"destination": "Connected local MCP client", "review": review, "cite_moment": offer}
    data["review_incident"] = pending.incident(connection, turn_ref=turn, direction="first")
    for name, method, check in (
        ("coverage", connection.inspect_check, "coverage"),
        ("inspect_check", connection.inspect_check, "arrival"),
        ("inspect_support", connection.inspect_support, "arrival"),
    ):
        result = method(turn_ref=turn, check_id=check)
        if result["status"] != "ready":
            raise ValueError
        result.pop("turn_ref")
        data[name] = result
    data["inspect_neighbors"] = inspect_neighbors(
        connection, pending.inspection, turn_ref=turn, event_ref=offer["event_ref"]
    )
    if (
        data["review_incident"].get("event_ref") != offer["event_ref"]
        or data["inspect_neighbors"]["status"] != "ready"
        or pending.cite(connection, turn) != offer
    ):
        raise ValueError
    return data


def summary(data):
    offer = data["cite_moment"]
    window = offer["window"]
    source, peak = offer["original"], offer["peak"]
    support = data["inspect_support"]
    row = data["inspect_check"]["row"]
    clocks = data["inspect_neighbors"]["fps"]
    return [
        data["review"]["question"],
        "Layer clocks · " + " · ".join(f"{name} {fps} fps" for name, fps in clocks.items()),
        f"{window['project']} · {window['interval_id']} · {window['recording_id']} · {window['revision']} · frame {source['sample']} at {source['seconds']} s",
        f"Arrival · baseline {source['baseline']:g} {source['unit']} · candidate {source['candidate']:g} {source['unit']} · {row['preferred']} preferred.",
        f"{support['paired_windows']} paired windows from {support['independent_recordings']} independent recordings.",
        f"Candidate peak {peak['candidate']:g} {peak['unit']} at sample {peak['sample']}.",
        offer["limitation"],
        support["limitation"],
    ]


def sheet(connection, pending, data, path):
    offer = data["cite_moment"]
    page = contact_sheet(
        connection,
        pending.inspection,
        turn_ref=connection.get_review()["turn_ref"],
        event_ref=offer["event_ref"],
    )
    page = page.replace("<h2>Event", '<h2 id="original" tabindex="-1">Event').replace(
        "<h2>After", '<h2 id="peak" tabindex="-1">After'
    )
    page = page.replace(
        '<div class="frames">',
        "<p>"
        + "<br>".join(map(escape, summary(data)))
        + '</p><a href="#peak">Step to sample 9</a><div class="frames">',
    )
    page = page.replace(
        "</main>", '<a href="#original">Return to the original sample 8</a></main>'
    )
    if pending.cite(connection, connection.get_review()["turn_ref"]) != offer:
        raise ValueError
    with path.open("x", encoding="utf-8") as out:
        out.write(page)


class LoopReview(ReviewConnection):
    """This synthetic host approves only a fixed pair of layer clocks."""

    def inspection_ids(self):
        return ["layer-timing"]

    def can_inspect(self):
        return self.get_review()["status"] == "ready"

    def inspect_check(self, *, turn_ref, check_id):
        review = self.get_review()
        denied = {"status": "unavailable"}
        if (
            review["status"] != "ready"
            or turn_ref != review["turn_ref"]
            or check_id != "layer-timing"
        ):
            return denied
        cases = layer_examples()
        if self.get_review() != review:
            return denied
        return {
            "status": "ready",
            "turn_ref": turn_ref,
            "check_id": check_id,
            "project": review["project"],
            "revision": review["evidence_revision"],
            "capture_hz": 6,
            "fps": {"front": 3, "back": 2},
            "limitation": (
                "Only the first mismatch is shown. A later front-layer reset remains possible. "
                "The short export lacks ticks. No comparison is available there."
            ),
            **{name: case.model_dump(mode="json") for name, case in cases.items()},
        }


def loop(root):
    root.mkdir()
    (root / "registry.toml").write_text(
        'schema = "projects-v1"\n[projects.layers]\nroot = "."\npolicy_version = "demo-v1"\ncapabilities = ["coverage"]\n'
    )
    launch = root / "launch.toml"
    launch.write_text("""schema = "review-launch-v1"
registry = "registry.toml"
project = "layers"
policy_version = "demo-v1"
selection = "wrap"
permitted_reviews = ["wrap"]
providers = ["coverage"]
[[reviews]]
id = "wrap"
label = "Which layer resets early?"
capability = "coverage"
latest = "loop-v1"
[[reviews.evidence]]
revision = "loop-v1"
sample = 6
unit = "tick"
completeness = "complete"
measurements = []
checks = ["layer-timing"]
""")
    return LoopReview(launch)


def run(args, root):
    if args.loop:
        connection = loop(root)
        if args.serve:
            asyncio.run(_serve(connection))
        else:
            review = connection.get_review()
            check = connection.inspect_check(
                turn_ref=review.pop("turn_ref"), check_id="layer-timing"
            )
            check.pop("turn_ref")
            print(json.dumps({"review": review, "inspect_check": check}))
        return
    launch, binding, pending = sample(root)
    if args.without_frames:
        pending.inspection = replace(pending.inspection, load=missing_frames)
    if args.stale:
        (root / "stop-02-export").write_bytes(b"changed")
    if args.missing:
        (root / "stop-02-export").unlink()
    if args.serve:
        asyncio.run(serve(launch, measurements=binding, pending=pending))
        return
    connection = ReviewConnection(launch, measurements=binding)
    if args.answer:
        answer = answer_review(connection, pending)
        answer.pop("turn_ref", None)
        print(json.dumps(answer))
        if answer["status"] != "ready":
            raise SystemExit(1)
        return
    data = preview(connection, pending)
    offer = data["cite_moment"]
    if args.sheet:
        sheet(connection, pending, data, args.sheet)
        print("Saved the offline contact sheet.")
    elif args.save or args.reopen:
        request = offer["request_id"]
        folder = Path.cwd() / request
        history = DecisionHistory(
            folder,
            lambda: replace(
                facts(binding.inputs),
                checks=("arrival",),
                events=AuthorityResult("insufficient", "stop"),
            ),
        )
        if args.save:
            draft = history.draft(connection, reason=args.reason)
            folder.mkdir(exist_ok=True)
            print(request + history.save(connection, draft, choice=args.save))
        else:
            if not args.reopen.startswith(request):
                raise ValueError
            print(*summary(data), sep="\n")
            print(
                "The separate scorecard and unlinked replay do not verify this timing comparison."
            )
            print(text(history._current(connection, args.reopen[len(request) :])))
    elif args.json:
        print(json.dumps(data))
    else:
        if args.restore and pending.choose(connection, offer, accept=True)["status"] != "ready":
            raise ValueError
        print(data["destination"])
        print(*summary(data), sep="\n")
        print(f"Current frame {pending.selection}. Only the reviewer can return with --return.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--answer", action="store_true")
    mode.add_argument("--return", dest="restore", action="store_true")
    mode.add_argument("--sheet", type=Path)
    mode.add_argument("--save", choices=("inconclusive", "reject"))
    mode.add_argument("--reopen")
    parser.add_argument("--reason", choices=["Review is incomplete."])
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--stale", action="store_true")
    case.add_argument("--missing", action="store_true")
    case.add_argument("--without-frames", action="store_true")
    case.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    if args.loop and not (args.serve or args.json):
        parser.error("Use --loop with --serve or --json.")
    if bool(args.save) != bool(args.reason):
        parser.error("Use --save with --reason 'Review is incomplete.'")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        try:
            run(args, Path(folder) / "session")
        except (ValueError, OSError, KeyError):
            parser.exit(1, "Review unavailable. Check the original evidence and output path.\n")
