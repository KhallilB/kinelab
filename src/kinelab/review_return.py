"""Resolve a single host-approved frame offer across review sessions."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock

from .comparisons.context import ReviewConnection
from .event_list import EventList, WindowRef
from .inspection_pack import Inspection, _inspect
from .review_brief import ReviewRequest
from .review_queue import permitted, review_incident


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


@dataclass
class Investigation:
    """Offer the measured source frame after inspecting its neighbors."""

    inspection: Inspection
    incomplete: Inspection
    selection: int

    def incident(self, connection: ReviewConnection, **args) -> dict:
        result = review_incident(connection, self.inspection.incidents, **args)
        if result["status"] == "ready":
            review = connection.get_review()
            if review["status"] != "ready" or review["turn_ref"] != args["turn_ref"]:
                return {"status": "unavailable"}
            result["reading_scope"] = (
                "Before and after are successive candidate readings. "
                "inspect_check compares baseline and candidate only at the originally selected "
                f"{review['unit']} {review['sample']}."
            )
        return result

    def question(self, connection: ReviewConnection) -> dict:
        review = connection.get_review()
        if review["status"] != "ready":
            return review
        window = self.inspection.incidents.window
        if (
            review["project"] != window.project
            or review["selection"] != window.interval_id
            or review["evidence_revision"] != window.revision
        ):
            return {"status": "unavailable"}
        check = connection.inspect_check(turn_ref=review["turn_ref"], check_id="coverage")
        if connection.get_review() != review:
            return {"status": "unavailable"}
        summary = check.get("summary", check)
        status = {
            "matched": "verified",
            "absent": "missing",
            "stale": "stale",
            "blocked": "blocked",
        }.get(summary["status"], "unavailable")
        review["evidence"] = {
            "scope": "Comparison files and interval coverage only. Check each measurement separately.",
            "status": status,
            "code": summary.get("code", "check_unavailable"),
            "next_step": summary.get("next_step", "Check access and reopen the review."),
        }
        return review

    def cite(self, connection: ReviewConnection, turn_ref: str) -> dict:
        offer = self._citation(connection, turn_ref)
        offer.pop("next_sample", None)
        return offer

    def _citation(self, connection, turn_ref):
        try:
            return self._offer(connection, turn_ref)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
            return _refuse()

    def _offer(self, connection, turn):
        review = connection.get_review()
        window = self.inspection.incidents.window
        metric = connection.support_id()
        args = {"turn_ref": turn, "check_id": metric}
        support = connection.inspect_support(**args)
        if (
            support["status"] != "ready"
            or review["unit"] != "frame"
            or dict(connection._measurements.support.grouping.approved).get(window.interval_id)
            != window.recording_id
            or window != self.incomplete.incidents.window
        ):
            return _refuse()

        def read(source):
            result = review_incident(
                connection, source.incidents, turn_ref=turn, direction="first", metric=metric
            )
            _, pack = _inspect(connection, source, turn, result["event_ref"])
            return result, pack

        incident, pack = read(self.inspection)
        short, partial = read(self.incomplete)
        event = incident["incident"]
        center = review["sample"]
        if (
            not pack
            or not partial
            or short["incident"] != event
            or event["sample"] != center
            or event["source_tick"] != center
        ):
            return _refuse()
        (action,) = (
            a.action
            for a in pack.candidate.recording.events.samples[1].actions
            if a.event_id == event["event"] and a.action.actor_id == event["actor"]
        )
        rows = []
        for track, cut in (
            (pack.baseline, partial.baseline),
            (pack.candidate, partial.candidate),
        ):
            full = track.recording.events
            reduced = cut.recording.events
            if (
                full.source_timebase != reduced.source_timebase
                or full.samples[:-1] != reduced.samples
                or tuple(s.source_tick for s in full.samples)
                != (center - 1, center, center + 1)
            ):
                return _refuse()
            values = []
            for sample in full.samples:
                (reading,) = (
                    m
                    for a in sample.actions
                    if a.event_id == event["event"] and a.action == action
                    for m in a.measurements
                    if m.metric_id == metric
                )
                if (
                    sample.displayed_sample != sample.source_tick
                    or reading.unit != event["unit"]
                ):
                    return _refuse()
                values.append(reading.value)
            rows.append(values)

        if (
            connection.inspect_support(**args) != support
            or not permitted(connection, self.incomplete.incidents)
            or not permitted(connection, self.inspection.incidents)
        ):
            return _refuse()
        check = connection.inspect_check(**args)
        row = check["row"]
        if (
            check["status"] != "ready"
            or row["unit"] != event["unit"]
            or any(
                values[1] != Fraction(str(row[role]))
                for role, values in zip(("baseline", "candidate"), rows, strict=True)
            )
            or connection.get_review() != review
        ):
            return _refuse()
        evidence = connection._measurements.inputs["evidence"]
        pins = [
            connection._initial.launch_sha256,
            *evidence.receipt_digests,
            sorted(connection._measurements.support.grouping.approved),
            self.inspection.digest,
            self.incomplete.digest,
            metric,
            row["preferred"],
        ]
        peak = max(range(3), key=rows[1].__getitem__)
        baseline_peak = max(range(3), key=rows[0].__getitem__)
        return {
            "status": "ready",
            "schema": "source-return-v1",
            "request_id": sha256(json.dumps(pins).encode()).hexdigest(),
            "event_ref": incident["event_ref"],
            "window": window.model_dump(),
            "measurement": metric,
            "original": {
                "sample": center,
                "seconds": event["seconds"],
                "baseline": row["baseline"],
                "candidate": row["candidate"],
                "unit": row["unit"],
            },
            "next_sample": {
                "sample": center + 1,
                "seconds": str(pack.candidate.recording.events.samples[2].seconds),
                "unit": row["unit"],
                "full_export": {"baseline": float(rows[0][2]), "candidate": float(rows[1][2])},
                "short_export": {"baseline": None, "candidate": None},
            },
            "baseline_peak": {
                "sample": center - 1 + baseline_peak,
                "seconds": str(pack.baseline.recording.events.samples[baseline_peak].seconds),
                "baseline": float(rows[0][baseline_peak]),
                "unit": row["unit"],
            },
            "peak": {
                "sample": center - 1 + peak,
                "seconds": str(pack.candidate.recording.events.samples[peak].seconds),
                "candidate": float(rows[1][peak]),
                "unit": row["unit"],
            },
            "incomplete": {"sample": center + 1, "candidate": None, "unit": row["unit"]},
            "limitation": f"The {event['maximum']} {event['unit']} limit is an inspection trigger only. The short export omits the last sample. Its value is unknown there. Source timing cannot establish cause.",
            "next_step": f"Only the reviewer can return to {window.recording_id}, frame {center} ({window.revision}).",
        }

    def choose(self, connection, offer, *, accept: bool):
        if accept is not True:
            return _refuse()
        current = self.cite(connection, connection.get_review().get("turn_ref"))
        if current["status"] != "ready" or current != offer:
            return _refuse()
        self.selection = current["original"]["sample"]
        return current
