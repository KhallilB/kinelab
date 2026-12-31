from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, field_validator, model_validator

from .observed_motion import MetricDeclaration, MotionEvent, Timebase
from .pairing import Identifier


class Event(MotionEvent):
    owner: Identifier
    side: Identifier
    path: tuple[Identifier, ...]


class Sampling(MetricDeclaration):
    ticks: tuple[int, ...] = Field(min_length=1)
    rounding: Literal["none"]

    @field_validator("ticks")
    @classmethod
    def increasing_ticks(cls, ticks: tuple[int, ...]) -> tuple[int, ...]:
        if any(a >= b for a, b in pairwise(ticks)):
            raise ValueError("invalid_sampling")
        return ticks


class _Model(BaseModel, extra="forbid", frozen=True, strict=True, hide_input_in_errors=True):
    pass


class Limit(_Model):
    sampling: Sampling
    maximum: int | FiniteFloat


class Series(_Model):
    sampling: Sampling
    values: tuple[int | FiniteFloat, ...]


class IntervalRule(_Model):
    interval_id: Identifier
    events: tuple[Event, ...] = Field(min_length=1)
    limits: tuple[Limit, ...]

    @model_validator(mode="after")
    def unique_metric_ids(self) -> Self:
        if len({limit.sampling.metric_id for limit in self.limits}) != len(self.limits):
            raise ValueError("duplicate_metric_id")
        return self


class IntervalTrace(_Model):
    interval_id: Identifier
    events: tuple[Event, ...]
    series: tuple[Series, ...]


class AuthorityPolicy(_Model):
    project: Identifier
    timebase: Timebase
    intervals: tuple[IntervalRule, ...] | None

    @field_validator("intervals")
    @classmethod
    def valid_plan(
        cls, intervals: tuple[IntervalRule, ...] | None
    ) -> tuple[IntervalRule, ...] | None:
        if intervals is not None and (
            not intervals or len({rule.interval_id for rule in intervals}) != len(intervals)
        ):
            raise ValueError("invalid_interval_plan")
        return intervals


class Trace(_Model):
    project: Identifier
    timebase: Timebase
    intervals: tuple[IntervalTrace, ...]


@dataclass(frozen=True)
class AuthorityResult:
    status: Literal[
        "verified", "inapplicable", "insufficient", "event_mismatch", "limit_exceeded"
    ]
    interval_id: str | None = None


def _check_interval(rule: IntervalRule, actual: IntervalTrace) -> AuthorityResult | None:
    if Counter(actual.events) != Counter(rule.events):
        return AuthorityResult("event_mismatch", rule.interval_id)

    samples = {series.sampling: series.values for series in actual.series}
    if len(samples) != len(actual.series) or len(samples) != len(rule.limits):
        return AuthorityResult("insufficient", rule.interval_id)
    for limit in rule.limits:
        values = samples.get(limit.sampling, ())
        if len(values) != len(limit.sampling.ticks):
            return AuthorityResult("insufficient", rule.interval_id)
        if max(values) > limit.maximum:
            return AuthorityResult("limit_exceeded", rule.interval_id)
    return None


def check_authority(policy: AuthorityPolicy, trace: Trace | None) -> AuthorityResult:
    """Only an explicit null interval plan makes event checks inapplicable."""
    if policy.intervals is None:
        return AuthorityResult("inapplicable")
    if trace is None or trace.project != policy.project or trace.timebase != policy.timebase:
        return AuthorityResult("insufficient", policy.intervals[0].interval_id)

    by_id: dict[str, list[IntervalTrace]] = defaultdict(list)
    for item in trace.intervals:
        by_id[item.interval_id].append(item)

    for rule in policy.intervals:
        matches = by_id[rule.interval_id]
        if len(matches) != 1:
            return AuthorityResult("insufficient", rule.interval_id)
        failure = _check_interval(rule, matches[0])
        if failure:
            return failure
    if len(by_id) != len(policy.intervals):
        return AuthorityResult("insufficient")
    return AuthorityResult("verified")
