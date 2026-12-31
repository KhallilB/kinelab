"""Compare observed layer frames at exact planned ticks."""

from collections.abc import Mapping
from fractions import Fraction
from hashlib import sha256
from typing import Self

from pydantic import BaseModel, Field, model_validator

from .event_list import DisplayedSample, ObservedAction
from .mapping import MappedTable
from .observed_motion import Timebase
from .pairing import Comparison, Coverage, Identifier, compare


class LayerClock(BaseModel, frozen=True, strict=True, extra="forbid"):
    name: Identifier
    frames: int = Field(gt=0)
    fps: int = Field(gt=0)
    offset: int

    def frame_at(self, tick: int, *, hz: int) -> int:
        """Offset is the capture tick where this loop starts frame zero."""
        return ((tick - self.offset) * self.fps // hz) % self.frames


class LayerPlan(BaseModel, frozen=True, strict=True, extra="forbid"):
    hz: int = Field(gt=0)
    start: int
    stop: int
    facings: tuple[Identifier, ...] = Field(min_length=1)
    layers: tuple[LayerClock, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_windows(self) -> Self:
        if self.start >= self.stop or len(set(self.facings)) != len(self.facings):
            raise ValueError("invalid_windows")
        if len({layer.name for layer in self.layers}) != len(self.layers):
            raise ValueError("duplicate_clock")
        return self


class FrameDifference(BaseModel, frozen=True):
    tick: int
    facing: Identifier
    layer: Identifier
    planned: int
    baseline: int
    candidate: int


class LayerResult(BaseModel, frozen=True):
    coverage: Comparison
    first_difference: FrameDifference | None

    def summary(self) -> str:
        c = self.coverage
        text = f"Coverage {c.status}. Planned {c.expected} samples."
        if c.status == "blocked":
            return (
                f"{text} Baseline missing {c.baseline.missing}, extra {c.baseline.unexpected}."
                f" Candidate missing {c.candidate.missing}, extra {c.candidate.unexpected}."
            )
        d = self.first_difference
        if d is None:
            return f"{text} No frame difference observed."
        return (
            f"{text} First difference at tick {d.tick} facing {d.facing}, layer {d.layer}."
            f" Planned frame {d.planned}, baseline {d.baseline}, candidate {d.candidate}."
        )


def map_pose(
    index: int,
    *,
    lead_in: int,
    hz: int,
    source: Timebase | None,
    events: Mapping[int, tuple[ObservedAction, ...]],
) -> DisplayedSample:
    """A source tick indicates clock alignment only. Confirm presence in the recording."""
    if source is None:
        raise ValueError("missing_clock")
    if any(type(value) is not int for value in (index, lead_in, hz)):
        raise ValueError("invalid_clock")
    if index < 0 or lead_in < 0 or hz <= 0:
        raise ValueError("invalid_clock")
    seconds = Fraction(index + lead_in, hz)
    tick = seconds * source.denominator / source.numerator
    exact = tick.numerator if tick.denominator == 1 else None
    return DisplayedSample(
        displayed_sample=index,
        seconds=seconds,
        source_tick=exact,
        actions=events.get(exact, ()) if exact is not None else (),
    )


def _observations(plan: LayerPlan, table: MappedTable) -> dict[tuple[int, str], dict[str, int]]:
    if table.profile is None:
        raise ValueError("missing_clock")
    clocks = {layer.name: layer for layer in plan.layers}
    samples: dict[tuple[int, str], dict[str, int]] = {}
    for row in table.rows:
        clock = clocks.get(row.metric_id)
        if clock is None:
            raise ValueError("missing_clock")
        tick = row.seconds * plan.hz
        if tick.denominator != 1:
            raise ValueError("unaligned_tick")
        if row.unit != "1" or row.value.denominator != 1 or not 0 <= row.value < clock.frames:
            raise ValueError("invalid_frame")
        frames = samples.setdefault((tick.numerator, row.interval_id), {})
        if clock.name in frames:
            raise ValueError("duplicate_frame")
        frames[clock.name] = row.value.numerator
    return samples


def compare_layers(
    plan: LayerPlan, baseline: MappedTable, candidate: MappedTable
) -> LayerResult:
    """Rows identify the facing, layer, capture time and observed zero-based frame."""
    left = _observations(plan, baseline)
    right = _observations(plan, candidate)
    windows = [(tick, face) for tick in range(plan.start, plan.stop) for face in plan.facings]
    expected = Coverage.model_validate(
        {
            "schema": "coverage-v1",
            "split": "layers",
            "dataset_sha256": sha256(plan.model_dump_json().encode()).hexdigest(),
            "evaluator_sha256": sha256(b"layer-frames-v1").hexdigest(),
            "windows": [f"{face}:{tick}" for tick, face in windows],
        }
    )

    def inventory(samples):
        ids = frozenset(
            f"{face}:{tick}"
            for (tick, face), frames in samples.items()
            if len(frames) == len(plan.layers) or f"{face}:{tick}" not in expected.windows
        )
        # In-memory observations can be empty even though coverage files cannot.
        return expected.model_copy(update={"windows": ids})

    coverage = compare(expected, inventory(left), inventory(right))
    if coverage.status == "blocked":
        return LayerResult(coverage=coverage, first_difference=None)
    for key in windows:
        tick, facing = key
        for layer in plan.layers:
            before, after = left[key][layer.name], right[key][layer.name]
            planned = layer.frame_at(tick, hz=plan.hz)
            if before != planned or after != planned:
                difference = FrameDifference(
                    tick=tick,
                    facing=facing,
                    layer=layer.name,
                    planned=planned,
                    baseline=before,
                    candidate=after,
                )
                return LayerResult(coverage=coverage, first_difference=difference)
    return LayerResult(coverage=coverage, first_difference=None)
