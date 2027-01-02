"""Reopen the displayed neighbors of an approved reviewer citation."""

from math import dist

from .answer import AnswerInvestigation, answer_review
from .comparisons.context import ReviewConnection
from .inspection_pack import inspect_neighbors
from .preview import _fingerprint


def replay(
    connection: ReviewConnection,
    pending: AnswerInvestigation,
    turn: str,
    citation: dict,
    *,
    selection: str | None = None,
) -> dict:
    """Only an authorized reviewer receives this snapshot. Reopen it on any scope change."""
    provider = pending.grant_revision
    source = pending.inspection
    incomplete = pending.incomplete
    revision = pending.revision()
    try:
        answer = answer_review(connection, pending)
        if (
            revision is None
            or answer["status"] != "ready"
            or answer["turn_ref"] != turn
            or citation != pending.cite(connection, turn)
            or citation["event_ref"] != answer["follow_up"]["event_ref"]
        ):
            raise ValueError
        evidence = inspect_neighbors(
            connection, source, turn_ref=turn, event_ref=citation["event_ref"]
        )
        if (
            evidence["status"] != "ready"
            or evidence["revision"] != answer["source"]["revision"]
        ):
            raise ValueError
        for row in evidence["frames"]:
            left, right = row["baseline"], row["candidate"]
            if (
                not left
                or not right
                or any(
                    side[key] is None for side in (left, right) for key in ("body", "object")
                )
            ):
                raise ValueError
            row["distance"] = dist(left["object"], right["object"])
            row["selection"] = _fingerprint([citation, source.digest, row["sample"]])
        sample = answer["frame"]
        if selection is not None:
            (sample,) = (f["sample"] for f in evidence["frames"] if f["selection"] == selection)
        if (
            pending.cite(connection, turn) != citation
            or answer_review(connection, pending) != answer
            or pending.revision() != revision
            or pending.grant_revision is not provider
            or pending.inspection is not source
            or pending.incomplete is not incomplete
            or not connection.same_turn(turn)
        ):
            raise ValueError
        return {
            **evidence,
            "window": answer["source"],
            "sample": sample,
            "original": answer["frame"],
        }
    except (KeyError, ValueError, TypeError):
        raise ValueError("replay_unavailable") from None
