"""One exploratory movement cue for an authorized analyst after study closure."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from statistics import mean

from pydantic.dataclasses import dataclass as validated

from .analysis import Identification, StudyAnalysis
from .assignments import _STRICT
from .controls import _digest
from .event_list import EventList, WindowRef
from .observed_motion import MetricUnit
from .pairing import Digest, Identifier


def _pin(events: EventList) -> str:
    return sha256(events.model_dump_json().encode()).hexdigest()


@validated(frozen=True, config=_STRICT)
class CueWindow:
    source: Digest
    window: WindowRef
    tick: int
    digest: Digest

    @classmethod
    def pin(cls, source: str, events: EventList, *, tick: int):
        events = EventList.model_validate(events)
        return cls(source, events.window, tick, _pin(events))


@validated(frozen=True, config=_STRICT)
class CuePlan:
    export: Digest
    event_id: Identifier
    metric_id: Identifier
    unit: MetricUnit
    windows: tuple[CueWindow, ...]

    @property
    def fingerprint(self) -> str:
        return _digest(
            [
                self.export,
                self.event_id,
                self.metric_id,
                self.unit,
                [(p.source, p.window.model_dump(), p.tick, p.digest) for p in self.windows],
            ]
        )


@dataclass(frozen=True)
class CueCase:
    window: WindowRef
    tick: int
    seconds: Fraction
    sample: int
    value: Fraction
    rater: int


@dataclass(frozen=True)
class CueGroup:
    cases: tuple[CueCase, ...]

    @property
    def count(self):
        return len(self.cases)

    @property
    def sources(self):
        return len({c.window.recording_id for c in self.cases})

    @property
    def mean(self):
        values = {c.window.recording_id: c.value for c in self.cases}
        return mean(values.values()) if values else None


@dataclass(frozen=True)
class CueResult:
    fingerprint: str
    event_id: str
    metric_id: str
    unit: str
    sources: int
    raters: int
    detected: CueGroup
    missed: CueGroup
    abstained: CueGroup

    @property
    def difference(self):
        left, right = self.detected.mean, self.missed.mean
        return None if left is None or right is None else left - right

    @property
    def limitation(self):
        note = (
            "Exploratory only. One cue, no adjustment for multiple comparisons. "
            "Sources and raters may overlap. This cannot establish cause or significance."
        )
        if self.difference is None:
            return note + " An empty group prevents a comparison."
        if min(self.detected.sources, self.missed.sources) == 1:
            return note + " A group contains just one recording."
        return note


def _read(plan, pin, load):
    events = EventList.model_validate(load(pin.window))
    if events.window != pin.window or _pin(events) != pin.digest:
        raise ValueError
    [(sample, metric)] = [
        (s, m)
        for s in events.samples
        if s.source_tick == pin.tick
        for action in s.actions
        if action.event_id == plan.event_id
        for m in action.measurements
        if m.metric_id == plan.metric_id
    ]
    if metric.unit != plan.unit:
        raise ValueError
    return sample.displayed_sample, sample.seconds, metric.value


def compare_cue(
    analysis: StudyAnalysis,
    rows: tuple[Identification, ...],
    plan: CuePlan,
    *,
    revision: Callable[[], int | None],
    grant: Callable[[], str | None],
    load: Callable[[WindowRef], EventList],
) -> CueResult:
    """Use one host revision for closure, consent, verified sources and analyst access.
    Advance it atomically on every change, including withdrawal and regrant.
    Return None during updates or when unavailable."""
    fingerprint = plan.fingerprint

    def authorize():
        if grant() != fingerprint:
            raise ValueError

    def current():
        value = revision()
        if type(value) is not int or value < 0:
            raise ValueError
        return value

    try:
        initial = current()
        authorize()
        result = analysis.reopen(approved_export=plan.export, identifications=rows)
        if result.endpoint != "identification":
            raise ValueError
        _, assigned, choices, _ = analysis._verified(plan.export, rows)
        pins = {p.source: p for p in plan.windows}
        if (
            pins.keys() != {e.source_sha256 for e in assigned.protocol.examples}
            or len(pins) != len(plan.windows)
            or len({p.window.recording_id for p in plan.windows}) != len(pins)
            or len({p.window.project for p in plan.windows}) != 1
        ):
            raise ValueError
        values = {}
        for source, pin in pins.items():
            authorize()
            values[source] = _read(plan, pin, load)

        detected, missed, abstained = [], [], []
        for number, rater in enumerate(assigned.protocol.raters, start=1):
            for answer in assigned.answers_for(rater):
                source = answer.example.source_sha256
                choice = choices[rater, answer.token]
                pin = pins[source]
                sample, seconds, value = values[source]
                case = CueCase(pin.window, pin.tick, seconds, sample, value, number)
                if choice is None:
                    abstained.append(case)
                elif choice == answer.example.stratum.identity:
                    detected.append(case)
                else:
                    missed.append(case)

        report = CueResult(
            fingerprint,
            plan.event_id,
            plan.metric_id,
            plan.unit,
            result.sources,
            result.raters,
            CueGroup(tuple(detected)),
            CueGroup(tuple(missed)),
            CueGroup(tuple(abstained)),
        )
        for pin in plan.windows:
            authorize()
            _read(plan, pin, load)
        authorize()
        analysis.reopen(approved_export=plan.export, identifications=rows)
        authorize()
        if current() != initial:
            raise ValueError
        return report
    except Exception:  # noqa: BLE001 - Provider errors can reveal private diagnostics.
        raise ValueError("cue_unavailable") from None
