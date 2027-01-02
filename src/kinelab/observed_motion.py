from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from .pairing import Coverage, Identifier

LengthUnit = Literal["mm", "cm", "m", "[in_i]", "[ft_i]"]
MetricUnit = Literal[
    LengthUnit, "1", "%", "s", "ms", "rad", "deg", "m/s", "mm/s", "m/s2", "rad/s", "N"
]


class _ObservationModel(BaseModel, extra="forbid", frozen=True, strict=True):
    pass


class Timebase(_ObservationModel, revalidate_instances="always"):
    """Rational seconds per tick, measured from the recording's tick zero."""

    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)


class CoordinateFrame(_ObservationModel):
    frame_id: Identifier
    origin: Identifier
    axes: tuple[Identifier, Identifier, Identifier]
    handedness: Literal["left", "right"]
    length_unit: LengthUnit

    @field_validator("axes")
    @classmethod
    def distinct_axes(cls, axes: tuple[str, str, str]) -> tuple[str, str, str]:
        if len(set(axes)) != len(axes):
            raise ValueError("duplicate_axis_name")
        return axes


class Action(_ObservationModel):
    kind: Identifier
    actor_id: Identifier


class MetricDeclaration(_ObservationModel):
    """Declare a metric using one supported, case-sensitive UCUM code."""

    metric_id: Identifier
    unit: MetricUnit


class ObservationMetadata(_ObservationModel):
    source_id: Identifier
    recording_id: Identifier
    interval_id: Identifier
    coordinate_frame: CoordinateFrame
    action: Action
    metrics: tuple[MetricDeclaration, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_metrics(self) -> Self:
        if len({metric.metric_id for metric in self.metrics}) != len(self.metrics):
            raise ValueError("duplicate_metric_id")
        return self


class MotionEvent(_ObservationModel):
    event_id: Identifier
    tick: int


class MotionObservation(_ObservationModel):
    metadata: ObservationMetadata
    timebase: Timebase
    start_tick: int
    end_tick: int
    events: tuple[MotionEvent, ...]

    @model_validator(mode="after")
    def valid_interval(self) -> Self:
        if self.start_tick >= self.end_tick:
            raise ValueError("invalid_interval")
        if any(not self.start_tick <= event.tick <= self.end_tick for event in self.events):
            raise ValueError("event_outside_interval")
        if len({event.event_id for event in self.events}) != len(self.events):
            raise ValueError("duplicate_event_id")
        return self


def normalize_observation(
    source: MotionObservation, coverage: Coverage, destination: Timebase
) -> MotionObservation:
    """Project the interval and events onto a clock with the same tick zero."""
    if source.metadata.interval_id not in coverage.windows:
        raise ValueError("interval_outside_coverage")

    numerator = source.timebase.numerator * destination.denominator
    denominator = source.timebase.denominator * destination.numerator

    def destination_tick(source_tick: int) -> int:
        tick, remainder = divmod(source_tick * numerator, denominator)
        if remainder:
            raise ValueError("nonrepresentable_boundary")
        return tick

    return MotionObservation(
        metadata=source.metadata,
        timebase=destination,
        start_tick=destination_tick(source.start_tick),
        end_tick=destination_tick(source.end_tick),
        events=tuple(
            MotionEvent(event_id=event.event_id, tick=destination_tick(event.tick))
            for event in source.events
        ),
    )
