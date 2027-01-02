"""Reopen an approved comparison with the original pair of receipt digests."""

import argparse
import asyncio
import json
import logging
from pathlib import Path

from .comparisons.reopen import _Comparison

__all__ = ["main"]


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--launch", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--save", action="store_true")
    action.add_argument("--resume")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    if args.serve and args.save:
        parser.error("--serve requires --resume")
    connection = _Comparison(args.launch, args.resume)
    if args.serve:
        from .review_mcp import _serve

        logging.disable(logging.CRITICAL)
        asyncio.run(_serve(connection))
        return 0
    result = connection.result()
    if args.json:
        print(json.dumps(result))
    elif result["status"] == "ready":
        summary = result["summary"]
        print(summary["code"], summary["next_step"], result["reopen"], sep="\n")
    else:
        print(result["code"], result["next_step"], sep="\n")
    return {"ready": 0, "stale": 1}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
