"""Preview one grouped timing question or inspect it over local stdio."""

import argparse
import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from compare_layers import examples as layer_examples
from inspect_neighbors import demo
from review_support import sample as grouped
from share_decision import facts

from kinelab import summary as summary_files
from kinelab.answer import AnswerInvestigation, answer_review, missing_frames
from kinelab.authority import AuthorityResult
from kinelab.character_variations import GOALS, Variations
from kinelab.context import ReviewConnection
from kinelab.decision_record import DecisionHistory, SharedDecision, _chosen, _digest, text
from kinelab.inspection_pack import contact_sheet, inspect_neighbors
from kinelab.model_answer import ApprovedModel, ModelGrant
from kinelab.review_mcp import _serve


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
    following = offer["next_sample"]
    full = following["full_export"]
    support = data["inspect_support"]
    row = data["inspect_check"]["row"]
    clocks = data["inspect_neighbors"]["fps"]
    return [
        data["review"]["question"],
        "Layer clocks · " + " · ".join(f"{name} {fps} fps" for name, fps in clocks.items()),
        f"{window['project']} · {window['interval_id']} · {window['recording_id']} · {window['revision']} · frame {source['sample']} at {source['seconds']} s",
        f"Arrival · baseline {source['baseline']:g} {source['unit']} · candidate {source['candidate']:g} {source['unit']} · {row['preferred']} preferred.",
        f"{support['paired_windows']} paired windows from {support['independent_recordings']} independent recordings.",
        (
            f"Full export · frame {following['sample']} at {following['seconds']} s · "
            f"baseline {full['baseline']:g} {following['unit']} · "
            f"candidate {full['candidate']:g} {following['unit']}."
        ),
        "Short export · both readings are unknown at that frame.",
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


def decision_reference(value):
    if not re.fullmatch("[0-9a-f]{128}", value):
        raise argparse.ArgumentTypeError("Use the complete reference from --save.")
    return value[:64], value[64:]


@dataclass(frozen=True)
class StopHistory(DecisionHistory):
    current_grant: Callable[[], bool]

    def marker(self, reference):
        grant = self.root / f"{reference}.shared"
        if self.root.is_symlink() or grant.is_symlink():
            raise ValueError
        return grant

    def draft(self, connection, *, reason):
        note = super().draft(connection, reason=reason)
        if not self.current_grant():
            raise ValueError
        return note | {"schema": "stop-decision-v1", "request_id": self.root.name}

    def note_path(self, reference):
        path = self.root / f"{reference}.json"
        if self.root.is_symlink() or path.is_symlink():
            raise ValueError
        return path

    def save(self, connection, draft, *, choice):
        reference = _digest(_chosen(draft, choice))
        note = self.note_path(reference)
        if self.marker(reference).exists() and not note.exists():
            raise ValueError
        return super().save(connection, draft, choice=choice)

    def _current(self, connection, reference):
        self.marker(reference)
        self.note_path(reference)
        note = super()._current(connection, reference)
        note.pop("request_id")
        note["schema"] = "decision-record-v1"
        return note

    def reopen(self, connection, reference):
        self.note_path(reference)
        try:
            return self._current(connection, reference)
        except ValueError:
            legacy = DecisionHistory(self.root, self.authorize)
            note = legacy._current(connection, reference)
        if not self.current_grant():
            raise ValueError
        return note


def pin_grant(pending):
    provider = pending.grant_revision
    revision = pending.revision()

    def current_grant():
        return (
            revision is not None
            and pending.revision() == revision
            and pending.grant_revision is provider
        )

    return current_grant


def decision_history(connection, binding, pending, request):
    current_grant = pin_grant(pending)

    def authorize():
        if not current_grant():
            return None
        turn = connection.get_review().get("turn_ref")
        if pending.cite(connection, turn).get("request_id") != request:
            return None
        return replace(
            facts(binding.inputs),
            checks=("arrival",),
            events=AuthorityResult("insufficient", "stop"),
        )

    return StopHistory(Path.cwd() / request, authorize, current_grant)


def file_version(path):
    try:
        stat = path.lstat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_ctime_ns


def approved_model(connection, path, digest):
    turn = connection.get_review()["turn_ref"]
    pin = ModelGrant("reviewer", "movement", "stop", "timing-groups-v1", turn, digest, 0)
    original = file_version(path)

    def revision():
        nonlocal original
        if file_version(path) != original:
            original = None
        return 0 if original else None

    return ApprovedModel(
        connection,
        pin,
        lambda: pin,
        revision,
        lambda: summary_files._read(path.parent, path.name, 1024 * 1024)[0],
    )


def approved_character(launch, connection, pending, approval):
    from character_draft import courier

    from kinelab.character_review import CharacterReview

    current_grant = pin_grant(pending)
    turn = connection.get_review().get("turn_ref")
    citation = pending.cite(connection, turn)
    if citation["status"] != "ready" or not current_grant():
        return None
    path = Path(approval[0])
    digest = approval[1]

    try:
        original = file_version(path)

        def load():
            nonlocal original
            try:
                if original is None or file_version(path) != original:
                    raise ValueError
                data, snapshot = summary_files._read(path.parent, path.name, 8192)
                if snapshot.sha256 != digest or file_version(path) != original:
                    raise ValueError
                return data
            except (ValueError, OSError):
                original = None
                raise ValueError("draft_unavailable") from None

        approved = load()
        review = CharacterReview(
            connection, pending, turn, citation, courier(launch), approved, load
        )
        return review if current_grant() else None
    except (ValueError, OSError):
        return None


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
    connection = ReviewConnection(launch, measurements=binding)
    decision = None
    ref = args.decision or args.share or args.revoke
    if ref is not None:
        request, reference = ref
        history = decision_history(connection, binding, pending, request)
        if args.revoke:
            history.marker(reference).unlink()
            print("Sharing stopped. The saved decision remains.")
            return
        if args.share:
            history.share(connection, reference)
            print("Shared for local reading.")
            return
        decision = SharedDecision(history, reference)
    if args.serve or args.propose or args.replay_proposals:
        from kept import bind_versions

        from kinelab.receipt import _reject_duplicate_fields

        character = (
            approved_character(launch, connection, pending, args.draft) if args.draft else None
        )
        if args.propose or args.replay_proposals:
            if character is None:
                raise ValueError
            replay = None
            goal = args.propose
            if path := args.replay_proposals:
                raw, _ = summary_files._read(path.parent, path.name, 8192)
                replay = json.loads(raw, object_pairs_hook=_reject_duplicate_fields)
                if not isinstance(replay, dict):
                    raise ValueError
                goal = replay["goal"]
            print(Variations(character).offline(goal, replay))
            return
        model = (
            approved_model(connection, Path(args.model[0]), args.model[1])
            if args.model
            else None
        )
        asyncio.run(
            _serve(
                connection,
                pending=pending,
                decision=decision,
                character=character,
                kept=bind_versions(launch, connection, pending, args.kept, args.variations),
                model=model,
                variations=Variations(character) if args.variations and character else None,
            )
        )
        return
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
        history = decision_history(connection, binding, pending, request)
        if args.save:
            draft = history.draft(connection, reason=args.reason)
            if history.root.is_symlink():
                raise ValueError
            history.root.mkdir(exist_ok=True)
            print(request + history.save(connection, draft, choice=args.save))
        else:
            if args.reopen[0] != request:
                raise ValueError
            print(*summary(data), sep="\n")
            print(
                "The separate scorecard and unlinked replay do not verify this timing comparison."
            )
            print(text(history.reopen(connection, args.reopen[1])))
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
    mode.add_argument("--propose", choices=GOALS)
    mode.add_argument("--replay-proposals", type=Path)
    parser.add_argument(
        "--kept", nargs=3, action="append", default=[], metavar=("FILE", "SHA256", "RECEIPT")
    )
    parser.add_argument("--variations", action="store_true")
    mode.add_argument("--answer", action="store_true")
    mode.add_argument("--return", dest="restore", action="store_true")
    mode.add_argument("--sheet", type=Path)
    mode.add_argument("--save", choices=("inconclusive", "reject"))
    mode.add_argument("--reopen", type=decision_reference)
    mode.add_argument("--share", type=decision_reference)
    mode.add_argument("--revoke", type=decision_reference)
    parser.add_argument("--decision", type=decision_reference)
    parser.add_argument("--model", nargs=2, metavar=("REPORT", "SHA256"))
    parser.add_argument("--draft", nargs=2, metavar=("FILE", "SHA256"))
    parser.add_argument("--reason", choices=["Review is incomplete."])
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--stale", action="store_true")
    case.add_argument("--missing", action="store_true")
    case.add_argument("--without-frames", action="store_true")
    case.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    if args.model and (not args.serve or args.loop):
        parser.error("Use --model with --serve for the stop review.")
    offline = args.propose or args.replay_proposals
    if args.draft and (not (args.serve or offline) or args.loop):
        parser.error("Use --draft with --serve or an offline comparison for the stop review.")
    if args.kept and (not args.serve or args.loop):
        parser.error("Use --kept with --serve for the stop review.")
    if args.variations and (not args.serve or not (args.draft or args.kept)):
        parser.error("Use --variations with --serve and --draft or --kept.")
    if offline and not args.draft:
        parser.error("Approve a draft with --draft.")
    if args.decision is not None and (not args.serve or args.loop):
        parser.error("Use --decision with --serve for the stop review.")
    if args.loop and not (args.serve or args.json):
        parser.error("Use --loop with --serve or --json.")
    if bool(args.save) != bool(args.reason):
        parser.error("Use --save with --reason 'Review is incomplete.'")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        try:
            run(args, Path(folder) / "session")
        except (ValueError, OSError, KeyError, RecursionError):
            if args.share:
                parser.exit(
                    1, "Could not share. Recheck the source and save older notes again.\n"
                )
            if args.save:
                parser.exit(
                    1,
                    "Could not save. Check the source and revoke any missing note's grant first.\n",
                )
            parser.exit(1, "Review unavailable. Check the original evidence and output path.\n")
