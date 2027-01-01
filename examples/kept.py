"""Review one synthetic draft on this machine and keep the latest receipt separately."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from kinelab.character_cohort import compare_character
from kinelab.character_decisions import CharacterDecisions
from kinelab.character_library import CharacterLibrary, ReviewedVersion
from kinelab.character_variations import KeptVersion, _context
from kinelab.context import ReviewConnection


def comparison(review):
    scope = review._connection, review._pending
    ctx = _context(review, review._inspect(*scope, review._turn))

    def source():
        return compare_character(
            ctx.plan, ctx.original, ctx.parent, approved=ctx.plan.fingerprint
        )

    def revision():
        return review._revision if review._authorized(*scope) else None

    return CharacterDecisions(Path.cwd(), ctx.parent.appearance, "owner", source, revision), ctx


def library(book, ctx, head):
    profile = ctx.plan.motions[0].intervals[0].profile
    return CharacterLibrary(
        profile.project,
        profile.subject,
        ctx.original.appearance,
        book.reviewer,
        (ReviewedVersion(book, ctx, head),),
    )


def bind_versions(launch, connection, pending, approvals, compare):
    from investigate import approved_character

    versions = {}
    for path, digest, head in approvals:
        review = approved_character(launch, connection, pending, (path, digest))
        if review is None:
            continue
        try:
            book, ctx = comparison(review)
            lib = library(book, ctx, head)
            grant = book.share(head, book.revision)
            lib.shared(grant)
            versions[book.scope] = KeptVersion(review, lib, grant, compare)
        except ValueError:
            continue
    return tuple(versions.values())


def run(args, root):
    from investigate import approved_character, sample

    launch, binding, pending = sample(root)
    connection = ReviewConnection(launch, measurements=binding)
    review = approved_character(launch, connection, pending, args.draft)
    if review is None:
        raise ValueError
    book, ctx = comparison(review)
    row = next(
        t
        for t in book.source().transitions
        if t.citation.point == "head" and t.citation.side == "entry"
    )
    if args.choose:
        note = sys.stdin.readline(242).removesuffix("\n")
        decision = book.prepare(row, choice=args.choose, note=note)
        if args.after != (decision.previous or "new"):
            raise ValueError
        print(book.save(decision).reference)
        return
    data = {
        "original": ctx.original.appearance,
        "draft": ctx.parent.appearance,
        "point": row.citation.point,
        "ticks": row.citation.ticks,
        "original_travel": row.original,
        "draft_travel": row.draft,
        "unit": row.unit,
    }
    if args.show is not None:
        lib = library(book, ctx, args.show)
        saved = lib.verify_history(lib.export_history())[-1]
        if saved.transition != row:
            raise ValueError
        data.update(choice=saved.choice, note=saved.note)
    elif not review._authorized(connection, pending):
        raise ValueError
    print(json.dumps(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--draft", required=True, nargs=2, metavar=("FILE", "SHA256"))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preview", action="store_true")
    action.add_argument("--show", metavar="RECEIPT")
    action.add_argument("--choose", choices=("Keep", "Revise", "Discard"))
    parser.add_argument("--after", metavar="RECEIPT")
    args = parser.parse_args()
    if (args.choose is None) != (args.after is None):
        parser.error("Use --choose with --after new or --after RECEIPT.")
    with TemporaryDirectory() as folder:
        try:
            run(args, Path(folder) / "session")
        except (ValueError, OSError, StopIteration):
            parser.exit(
                1,
                "Check the approved draft, latest receipt and one-line reason. Reopen before retrying.\n",
            )
