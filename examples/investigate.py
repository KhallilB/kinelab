"""Preview one grouped timing question or inspect it over local stdio."""

import argparse
import asyncio
import json
import logging
from dataclasses import replace
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_neighbors import demo
from review_support import sample as grouped
from share_decision import facts

from kinelab.authority import AuthorityResult
from kinelab.context import ReviewConnection
from kinelab.decision_record import DecisionHistory, text
from kinelab.inspection_pack import contact_sheet, inspect_neighbors
from kinelab.review_mcp import serve
from kinelab.review_queue import review_incident
from kinelab.review_return import Investigation


def sample(root):
    launch, binding = grouped(root)
    inputs = binding.inputs
    inputs["measures"] = tuple(
        m.model_copy(update={"minutes": False}) for m in inputs["measures"]
    )
    pending = Investigation(
        demo(launch, timing=True), demo(launch, timing=True, gap=True), selection=9
    )
    return launch, binding, pending


def preview(connection, pending):
    review = connection.get_review()
    if review["status"] != "ready":
        raise ValueError
    turn = review.pop("turn_ref")
    offer = pending.cite(connection, turn)
    if offer["status"] != "ready":
        raise ValueError
    data = {"destination": "Connected local MCP client", "review": review, "cite_moment": offer}
    data["review_incident"] = review_incident(
        connection, pending.inspection.incidents, turn_ref=turn, direction="first"
    )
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
    return [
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


def run(args, root):
    launch, binding, pending = sample(root)
    if args.stale:
        (root / "stop-02-export").write_bytes(b"changed")
    if args.serve:
        asyncio.run(serve(launch, measurements=binding, pending=pending))
        return
    connection = ReviewConnection(launch, measurements=binding)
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
        print(data["destination"], data["review"]["question"])
        print(*summary(data), sep="\n")
        print(f"Current frame {pending.selection}. Only the reviewer can return with --return.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--return", dest="restore", action="store_true")
    mode.add_argument("--sheet", type=Path)
    mode.add_argument("--save", choices=("inconclusive", "reject"))
    mode.add_argument("--reopen")
    parser.add_argument("--reason", choices=["Review is incomplete."])
    parser.add_argument("--stale", action="store_true")
    args = parser.parse_args()
    if bool(args.save) != bool(args.reason):
        parser.error("Use --save with --reason 'Review is incomplete.'")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        try:
            run(args, Path(folder) / "session")
        except (ValueError, OSError, KeyError):
            parser.exit(1, "Review unavailable. Check the original evidence and output path.\n")
