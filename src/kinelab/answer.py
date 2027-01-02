"""Answer one approved timing question in the current review turn."""

from collections.abc import Callable
from dataclasses import dataclass

from .comparisons.context import ReviewConnection
from .review_queue import permitted
from .review_return import Investigation, _refuse
from .summary import _refusal


def missing_frames(_):
    """Use as the host loader only for an approved but unavailable frame provider."""
    raise ImportError


@dataclass
class AnswerInvestigation(Investigation):
    """Host reads one stable, monotonic revision for all grants and sources.
    Advance it atomically with every change, including withdrawal and regrant.
    Return None during updates or when the snapshot is unavailable."""

    grant_revision: Callable[[], int | None]

    def revision(self) -> int | None:
        try:
            revision = self.grant_revision()
        except Exception:  # noqa: BLE001 - Host errors may expose private grant details.
            return None
        return revision if type(revision) is int and revision >= 0 else None

    def cite(self, connection: ReviewConnection, turn_ref: str) -> dict:
        if not isinstance(turn_ref, str):
            return _refuse()
        result = _read(connection, self, citation_turn=turn_ref)
        return result if result["status"] == "ready" else _refuse()


def answer_review(connection: ReviewConnection, pending: Investigation) -> dict:
    return _read(connection, pending)


def _read(connection, pending, *, citation_turn=None):
    unavailable = {
        "status": "unavailable",
        "next_step": "Check the selected review and its evidence before asking again.",
    }
    if not isinstance(pending, AnswerInvestigation):
        return unavailable
    full, short, provider = pending.inspection, pending.incomplete, pending.grant_revision
    revision = pending.revision()
    if revision is None:
        return unavailable
    question = pending.question(connection)
    metric = connection.support_id()
    if not metric or question["status"] != "ready":
        return unavailable
    turn = question["turn_ref"]
    if citation_turn is not None and turn != citation_turn:
        return unavailable
    window = full.incidents.window

    def permitted_sources():
        return (
            window == short.incidents.window
            and permitted(connection, full.incidents)
            and permitted(connection, short.incidents)
            and connection.approves_recording(window.interval_id, window.recording_id)
        )

    def current():
        return (
            pending.question(connection) == question
            and pending.revision() == revision
            and connection.same_turn(turn)
            and pending.grant_revision is provider
            and pending.inspection is full
            and pending.incomplete is short
        )

    evidence = question["evidence"]
    if evidence["status"] != "verified":
        code = evidence["code"]
        if code not in ("artifact_unavailable", "artifact_changed"):
            return unavailable
        if not permitted_sources() or not current():
            return unavailable
        return {
            "status": "unavailable",
            "turn_ref": turn,
            "code": code,
            "next_step": _refusal(code).next_step,
        }
    args = {"turn_ref": turn, "check_id": metric}
    check = connection.inspect_check(**args)
    support = connection.inspect_support(**args)
    if any(
        result["status"] != "ready"
        or result["turn_ref"] != turn
        or result["check_id"] != metric
        or result["evidence_revision"] != question["evidence_revision"]
        for result in (check, support)
    ):
        return unavailable

    def verified():
        return (
            permitted_sources()
            and connection.inspect_support(**args) == support
            and connection.inspect_check(**args) == check
            and current()
        )

    if full.load is missing_frames or short.load is missing_frames:
        if not verified():
            return unavailable
        return {
            "status": "unavailable",
            "turn_ref": turn,
            "code": "moment_unavailable",
            "next_step": "The frames are unavailable. Check the timing in this review instead.",
            "follow_up": {"tool": "inspect_check", "check_id": metric},
        }
    offer = pending._citation(connection, turn)
    if offer["status"] != "ready":
        return unavailable
    row = check["row"]
    source = offer["window"]
    original = offer["original"]
    if (
        source["project"] != question["project"]
        or source["revision"] != question["evidence_revision"]
        or source["interval_id"] != question["selection"]
        or row["window_id"] != question["selection"]
        or row["metric_id"] != metric
        or offer["measurement"] != metric
        or original["sample"] != question["sample"]
        or check["sample"] != original["sample"]
        or row["delta"] is None
        or any(row[key] != original[key] for key in ("baseline", "candidate", "unit"))
    ):
        return unavailable
    if pending._citation(connection, turn) != offer or not verified():
        return unavailable
    if citation_turn is not None:
        return offer
    return {
        "status": "ready",
        "schema": "review-answer-v1",
        "turn_ref": turn,
        "question": question["question"],
        "measurement": row,
        "source": source,
        "frame": original["sample"],
        "seconds": original["seconds"],
        "next_sample": offer["next_sample"],
        "incomplete": offer["incomplete"],
        "paired_windows": support["paired_windows"],
        "independent_recordings": support["independent_recordings"],
        "limitations": [check["limitation"], support["limitation"], offer["limitation"]],
        "follow_up": {"tool": "inspect_neighbors", "event_ref": offer["event_ref"]},
    }
