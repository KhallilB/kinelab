"""Step through authorized threshold violations without changing playback."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from pydantic import TypeAdapter

from .comparisons.context import ReviewConnection
from .event_list import EventList, WindowRef, _call_host, _require_access
from .pairing import Identifier

_METRIC = TypeAdapter(Identifier)
DIRECTIONS = ("first", "previous", "next", "current")


@dataclass(frozen=True)
class IncidentReview:
    launch: bytes
    window: WindowRef
    events_sha256: str
    can_inspect: Callable[[WindowRef], bool]
    load: Callable[[WindowRef], EventList]


def permitted(connection: ReviewConnection, source: IncidentReview | None) -> bool:
    scope = connection._initial
    if not source or not scope or connection._resume:
        return False
    review = connection.get_review()
    window = source.window
    if (
        scope.launch_sha256 != sha256(source.launch).hexdigest()
        or review.get("project") != window.project
        or review.get("selection") != window.interval_id
        or review.get("evidence_revision") != window.revision
        or not connection.can_inspect()
    ):
        return False
    try:
        _require_access(window, source.can_inspect)
        return True
    except ValueError:
        return False


def _stop(status):
    advice = {
        "stale": "Restore the approved evidence and reopen the review.",
        "denied": "Check review access and request a new turn.",
        "invalid_request": "Check the filter and start with first.",
    }
    return {"status": status, "next_step": advice[status]}


def review_incident(connection, source, *, turn_ref, direction, event_ref=None, metric=None):
    if direction not in DIRECTIONS or not isinstance(turn_ref, str):
        return _stop("invalid_request")
    if event_ref is not None and not isinstance(event_ref, str):
        return _stop("invalid_request")
    if metric is not None:
        try:
            _METRIC.validate_python(metric, strict=True)
        except ValueError:
            return _stop("invalid_request")

    def access():
        if not permitted(connection, source):
            return "denied"
        check = connection.inspect_check(turn_ref=turn_ref, check_id="coverage")
        if check["status"] != "ready":
            return "denied" if check["status"] == "unavailable" else "stale"
        return None

    if refusal := access():
        return _stop(refusal)
    try:
        events = EventList.model_validate(
            _call_host(source.load, source.window, failure="unavailable")
        )
        digest = sha256(events.model_dump_json().encode()).hexdigest()
        if digest != source.events_sha256 or events.window != source.window:
            raise ValueError
        answer = _select(events, digest, direction, event_ref, metric)
    except (ValueError, RecursionError):
        answer = _stop("stale")
    if refusal := access():
        return _stop(refusal)
    return answer


def _select(events, digest, direction, event_ref, metric):
    incidents = {}
    missing = observed = 0
    first_gap = expected = None
    previous = {}
    for sample in sorted(events.samples, key=lambda s: s.displayed_sample):
        current = {}
        index = sample.displayed_sample
        if expected is not None and index > expected:
            missing += index - expected
            if first_gap is None:
                first_gap = expected
            previous = {}
        expected = index + 1
        if sample.source_tick is None:
            missing += 1
            if first_gap is None:
                first_gap = index
        for event in sample.actions:
            for value in event.measurements:
                key = (event.action.actor_id, value.metric_id, value.unit)
                # Simultaneous readings have no unique successor baseline.
                current[key] = None if key in current else str(value.value)
                if value.value <= value.maximum:
                    continue
                ref = f"{digest}:{len(incidents)}"
                incidents[ref] = {
                    "source_tick": sample.source_tick,
                    "seconds": str(sample.seconds),
                    "sample": sample.displayed_sample,
                    "event": event.event_id,
                    "actor": event.action.actor_id,
                    "metric": value.metric_id,
                    "unit": value.unit,
                    "maximum": str(value.maximum),
                    "before": previous.get(key),
                    "after": str(value.value),
                }
        if any(metric is None or name == metric for _, name, _ in current):
            observed += 1
        previous = current

    if event_ref is not None and event_ref not in incidents:
        return _stop("stale")
    support = "unknown"
    if observed:
        support = "partial" if missing or observed < len(events.samples) else "observed"
    visible = [
        ref for ref, item in incidents.items() if metric is None or item["metric"] == metric
    ]
    if visible:
        if direction == "first" or (direction == "current" and event_ref is None):
            event_ref = visible[0]
        elif event_ref not in visible:
            return _stop("invalid_request")
        elif direction != "current":
            index = visible.index(event_ref) + (1 if direction == "next" else -1)
            if 0 <= index < len(visible):
                event_ref = visible[index]
    return {
        "status": "ready",
        "window": events.window.model_dump(),
        "metric": metric,
        "total": len(incidents),
        "visible": len(visible),
        "support": support,
        "missing": missing,
        "first_gap": first_gap,
        "event_ref": event_ref,
        "incident": incidents[event_ref] if visible else None,
        "clear_filter": metric is not None,
    }
