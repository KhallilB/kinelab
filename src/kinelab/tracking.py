"""Rebuild coverage for both verified receipts without storing client state."""

import argparse
import json
from pathlib import Path

from .comparisons.coverage import COVERAGE_LIMITATION, run_summaries

__all__ = ["COVERAGE_LIMITATION", "main", "run_summaries"]


def _text(result: dict) -> str:
    lines = [result["code"]]
    if result.get("schema") == "run-summaries-v1":
        lines.append(result["scope"])
        for role in ("baseline", "candidate"):
            run = result[role]
            lines.append(
                f"{role.title()} {result['unit']}: {run['covered']} of {run['expected']} covered, "
                f"{run['missing']} missing, {run['unexpected']} extra."
            )
            if run["changed"]:
                lines.append(f"Changed fields: {', '.join(run['changed'])}")
            lines.append(f"Receipt SHA-256: {run['receipt_sha256']}")
        lines.append(result["limitation"])
    lines.append(result["next_step"])
    return "\n".join(lines)


def main() -> int:
    from .comparisons.context import ReviewConnection

    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--launch", required=True, type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    connection = ReviewConnection(args.launch)
    review = connection.get_review()
    answer = connection.inspect_check(turn_ref=review.get("turn_ref", ""), check_id="coverage")
    if answer["status"] == "ready":
        result = answer.get("runs") or {
            "status": "unavailable",
            "code": "runs_unavailable",
            "next_step": "Ask the host for a review that shares run summaries.",
        }
    else:
        result = answer
    print(json.dumps(result) if args.json else _text(result))
    if result["status"] == "matched":
        return 0
    return 1 if result["status"] in ("blocked", "stale") else 2


if __name__ == "__main__":
    raise SystemExit(main())
