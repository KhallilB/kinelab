"""Render authorized replay evidence as plain text."""

from collections.abc import Callable
from fractions import Fraction
from itertools import pairwise
from typing import Self

from pydantic import BaseModel, field_validator, model_validator

from .observed_motion import Action, MetricDeclaration, Timebase
from .pairing import Identifier
from .workspace import Key


class EventListError(ValueError):
    """The diagnostic view cannot be opened."""


class _Model(
    BaseModel,
    extra="forbid",
    frozen=True,
    strict=True,
    hide_input_in_errors=True,
    revalidate_instances="always",
):
    pass


class WindowRef(_Model):
    project: Key
    recording_id: Identifier
    revision: Identifier
    interval_id: Identifier


class Diagnostic(MetricDeclaration, revalidate_instances="always"):
    value: Fraction
    maximum: Fraction


class ObservedAction(_Model):
    event_id: Identifier
    action: Action
    measurements: tuple[Diagnostic, ...] = ()

    @field_validator("action", mode="before")
    @classmethod
    def validate_action(cls, value: object) -> object:
        if isinstance(value, Action):
            return vars(value)
        return value


class DisplayedSample(_Model):
    displayed_sample: int
    seconds: Fraction
    source_tick: int | None
    actions: tuple[ObservedAction, ...] = ()


class EventList(_Model):
    window: WindowRef
    source_timebase: Timebase
    samples: tuple[DisplayedSample, ...]

    @field_validator("source_timebase", mode="before")
    @classmethod
    def validate_timebase(cls, value: object) -> object:
        if isinstance(value, Timebase):
            return vars(value)
        return value

    @model_validator(mode="after")
    def exact_sequence(self) -> Self:
        samples = sorted(self.samples, key=lambda sample: sample.displayed_sample)
        if any(
            first.displayed_sample == second.displayed_sample or first.seconds >= second.seconds
            for first, second in pairwise(samples)
        ):
            raise ValueError("invalid_sample_order")
        step = Fraction(self.source_timebase.numerator, self.source_timebase.denominator)
        for sample in samples:
            if sample.source_tick is None:
                if sample.actions:
                    raise ValueError("actions_without_observation")
            elif sample.seconds != sample.source_tick * step:
                raise ValueError("unaligned_source_tick")
        return self


def _call_host[T](provider: Callable[[WindowRef], T], window: WindowRef, *, failure: str) -> T:
    try:
        return provider(window)
    except Exception:  # noqa: BLE001
        raise EventListError(failure) from None


def _require_access(window: WindowRef, can_inspect: Callable[[WindowRef], bool]) -> None:
    if _call_host(can_inspect, window, failure="diagnostics_denied") is not True:
        raise EventListError("diagnostics_denied")


def render_event_list(
    window: WindowRef,
    *,
    can_inspect: Callable[[WindowRef], bool],
    load: Callable[[WindowRef], EventList],
) -> str:
    """The host checks caller and study stage, and loads verified evidence for the pin."""
    try:
        window = WindowRef.model_validate(window)
    except ValueError:
        raise EventListError("invalid_window") from None
    _require_access(window, can_inspect)
    loaded = _call_host(load, window, failure="diagnostics_unavailable")
    _require_access(window, can_inspect)
    if not isinstance(loaded, EventList):
        raise EventListError("invalid_event_list")
    try:
        events = EventList.model_validate(loaded)
    except (ValueError, RecursionError):
        raise EventListError("invalid_event_list") from None
    if events.window != window:
        raise EventListError("window_mismatch")
    try:
        return _text(events)
    except ValueError:
        raise EventListError("invalid_event_list") from None


def _text(events: EventList) -> str:
    window = events.window
    lines = [
        f"Project {window.project}.",
        f"Window {window.interval_id}. Recording {window.recording_id}, revision {window.revision}.",
    ]
    if not events.samples:
        lines.append("No displayed samples.")
    for sample in sorted(events.samples, key=lambda sample: sample.displayed_sample):
        tick = "unavailable" if sample.source_tick is None else str(sample.source_tick)
        lines.extend(
            (
                "",
                f"Displayed sample {sample.displayed_sample}. Time {sample.seconds} s. Source tick {tick}.",
            )
        )
        if sample.source_tick is None:
            lines.append("No recorded observation at this sample.")
        elif not sample.actions:
            lines.append("No recorded actions at this sample.")
        for item in sample.actions:
            action = item.action
            lines.append(
                f"Actor {action.actor_id}. Action {action.kind}. Event {item.event_id}."
            )
            for metric in item.measurements:
                reason = "Above maximum" if metric.value > metric.maximum else "Within maximum"
                lines.append(
                    f"{metric.metric_id} measured {metric.value} {metric.unit}. "
                    f"Maximum {metric.maximum} {metric.unit}. {reason}."
                )
    return "\n".join(lines)
