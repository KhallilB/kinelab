"""Answer one approved timing question in the current review turn."""

from collections.abc import Callable
from dataclasses import dataclass

from .context import ReviewConnection
from .review_queue import permitted
from .review_return import Investigation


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


def answer_review(connection: ReviewConnection, pending: Investigation) -> dict:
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
    if not metric or question.get("evidence", {}).get("status") != "verified":
        return unavailable
    turn = question["turn_ref"]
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
    offer = pending.cite(connection, turn)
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
    if (
        pending.cite(connection, turn) != offer
        or not permitted(connection, full.incidents)
        or not permitted(connection, short.incidents)
        or connection.inspect_support(**args) != support
        or connection.inspect_check(**args) != check
        or pending.question(connection) != question
        or pending.revision() != revision
        or pending.grant_revision is not provider
        or pending.inspection is not full
        or pending.incomplete is not short
    ):
        return unavailable
    return {
        "status": "ready",
        "schema": "review-answer-v1",
        "turn_ref": turn,
        "question": question["question"],
        "measurement": row,
        "source": source,
        "frame": original["sample"],
        "seconds": original["seconds"],
        "incomplete": offer["incomplete"],
        "paired_windows": support["paired_windows"],
        "independent_recordings": support["independent_recordings"],
        "limitations": [check["limitation"], support["limitation"], offer["limitation"]],
        "follow_up": {"tool": "inspect_neighbors", "event_ref": offer["event_ref"]},
    }
