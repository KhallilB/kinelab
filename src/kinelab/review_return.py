"""Resolve a single host-approved frame offer across review sessions."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock

from .context import ReviewConnection
from .event_list import EventList, WindowRef
from .review_brief import ReviewRequest


@dataclass(frozen=True)
class Pin:
    request: ReviewRequest
    window: WindowRef
    event: str
    subject: str
    draft: str
    profile: str
    layers: tuple[str, ...]
    evidence: str
    original: int
    destination: int
    destination_tick: int


def _moment(events: EventList, pin: Pin, index: int) -> dict:
    (sample,) = (s for s in events.samples if s.displayed_sample == index)
    (action,) = (
        a
        for a in sample.actions
        if a.event_id == pin.event and a.action.actor_id == pin.subject
    )
    (metric,) = [m for m in action.measurements if m.metric_id == pin.request.check_id] or [
        None
    ]
    return {
        "sample": index,
        "seconds": str(sample.seconds),
        "source_tick": sample.source_tick,
        "value": str(metric.value) if metric else None,
        "unit": metric.unit if metric else None,
        "maximum": str(metric.maximum) if metric else None,
        "above_limit": str(max(metric.value - metric.maximum, 0)) if metric else None,
    }


def _refuse():
    return {
        "status": "unavailable",
        "code": "moment_unavailable",
        "next_step": "Keep the current view. Reopen the approved request and verify both frames.",
    }


@dataclass
class PendingReturn:
    pin: Pin
    authorize: Callable[[], Pin | None]
    load: Callable[[], bytes]
    selection: int
    _id: str = field(default_factory=token_urlsafe, init=False)
    accepted: Pin | None = field(default=None, init=False)
    _lock: Lock = field(default_factory=Lock, init=False)

    _issued_pin: Pin = field(init=False)

    def __post_init__(self):
        self._issued_pin = self.pin

    def cite(self, connection: ReviewConnection, turn_ref: str) -> dict:
        review = connection.get_review()
        pin = self._issued_pin
        if (
            self.accepted is not None
            or self.pin != pin
            or review.get("status") != "ready"
            or review["turn_ref"] != turn_ref
            or review.get("brief", {}).get("request_id") != pin.request.request_id
            or review["project"] != pin.window.project
            or review["selection"] != pin.window.interval_id
            or pin.request.window_id != pin.window.interval_id
            or review["unit"] != "frame"
            or pin.destination_tick <= review["sample"]
            or pin.destination <= pin.original
        ):
            return _refuse()
        try:
            if self.authorize() != pin:
                return _refuse()
            data = self.load()
            if sha256(data).hexdigest() != pin.evidence:
                return _refuse()
            events = EventList.model_validate_json(data)
            if events.window != pin.window:
                return _refuse()
            original = _moment(events, pin, pin.original)
            destination = _moment(events, pin, pin.destination)
            if (
                original["source_tick"] != review["sample"]
                or destination["source_tick"] != pin.destination_tick
            ):
                return _refuse()
            check = connection.inspect_check(turn_ref=turn_ref, check_id=pin.request.check_id)
            row = check.get("row")
            if not row or row["baseline"] is None or original["value"] is None:
                return _refuse()
            unit, scale = ("s", 60) if row["unit"] == "min" else (row["unit"], 1)
            if (
                original["unit"] != unit
                or destination["unit"] not in (None, unit)
                or Fraction(original["value"]) != Fraction(str(row["baseline"])) * scale
                or self.authorize() != pin
                or connection.get_review() != review
                or self.pin != pin
                or self.accepted is not None
            ):
                return _refuse()
        except Exception:  # noqa: BLE001 - Host failures may include private source details.
            return _refuse()
        return {
            "schema": "review-moment-v1",
            "status": "ready",
            "id": self._id,
            "request_id": pin.request.request_id,
            "event": pin.event,
            "subject": pin.subject,
            "draft": pin.draft,
            "profile": pin.profile,
            "layers": list(pin.layers),
            "revision": pin.window.revision,
            "evidence_revision": review["evidence_revision"],
            "measurement": pin.request.check_id,
            "original": original,
            "destination": destination,
            "limitation": (
                f"{pin.request.check_id} at frame {pin.destination} is unknown. The cause is unknown."
                if destination["value"] is None
                else "The cause is unknown."
            ),
            "next_step": "Only the reviewer can choose to open this frame.",
        }

    def choose(self, connection: ReviewConnection, offer: dict, *, accept: bool) -> dict:
        """Only the reviewer host calls this after displaying the proposed destination."""
        if accept is False:
            return {"status": "cancelled"}
        with self._lock:
            turn = connection.get_review().get("turn_ref")
            verified = self.cite(connection, turn)
            if accept is not True or verified["status"] != "ready":
                return _refuse()
            try:
                if json.dumps(offer, sort_keys=True) != json.dumps(verified, sort_keys=True):
                    return _refuse()
            except (ValueError, TypeError, RecursionError):
                return _refuse()
            self.selection = self._issued_pin.destination
            self.accepted = self._issued_pin
            return verified
