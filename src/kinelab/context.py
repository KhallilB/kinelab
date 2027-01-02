"""Read display-safe questions from one host-selected, trusted launch file."""

import json
from pathlib import Path

from .comparisons.context import MAX_ADVICE, MeasurementReview, ReviewConnection

__all__ = ["MAX_ADVICE", "MeasurementReview", "ReviewConnection"]


def _screen(page):
    from html import escape

    from .review_page import _page

    if page["status"] == "list_changed":
        return _page("Review list changed", "Restart without --offset and --list-id.")
    if page["status"] != "ready":
        return _page("Review list unavailable", "Check your access and reconnect.")
    rows = []
    for q in page["reviews"]:
        codes = " · ".join([q["id"], *q["blockers"], *q["actions"]])
        state = "Ready"
        if q["blockers"]:
            state = (
                "Incomplete export"
                if "incomplete_export" in q["blockers"]
                else "No evidence yet"
            )
        guidance = "Ask about this question." if q["actions"] else "No check is available here."
        rows.append(
            f"<details><summary>{escape(q['label'])} · {state}</summary>"
            f"<p>{guidance} <code>{escape(codes)}</code></p></details>"
        )
    body = "".join(rows) or "<p>No matching questions.</p>"
    if page["next_offset"] is not None:
        body += (
            f"<p>For more, run again with <code>--offset {page['next_offset']} "
            f"--list-id {page['list_id']}</code>.</p>"
        )
    return _page(
        "Review questions",
        f"Project {page['project']}. No evidence opened.",
        f'<div class="questions">{body}</div>',
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("launch", type=Path)
    parser.add_argument("--html", action="store_true")
    parser.add_argument("--status", choices=["ready", "blocked"])
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--list-id")
    args = vars(parser.parse_args())
    list_id = args.pop("list_id")
    screen = args.pop("html")
    data = ReviewConnection(args.pop("launch")).overview(**args)
    paging = args["offset"] or list_id is not None
    if data["status"] == "ready" and paging and list_id != data["list_id"]:
        data = {"status": "list_changed"}
    print(_screen(data) if screen else json.dumps(data))
    raise SystemExit(0 if data["status"] == "ready" else 2)
