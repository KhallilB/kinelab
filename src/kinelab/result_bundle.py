"""Read a single reviewed metric from host-admitted exports."""

import csv
import json
from dataclasses import dataclass, field
from hashlib import sha256
from io import StringIO
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from .observed_motion import MetricUnit
from .pairing import Digest, Identifier
from .receipt import _reject_duplicate_fields

_Number = Annotated[str, Field(pattern=r"^-?[0-9]+(\.[0-9]+)?$")]
_VALUE = TypeAdapter(_Number)
_Precision = Literal["rounded", "exact"]


class _Context(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    run_id: Identifier
    split: Identifier
    metric_id: Identifier
    unit: MetricUnit
    revision: Identifier
    source_sha256: Digest


class BundleBinding(_Context):
    summary_sha256: Digest
    intervals: frozenset[Identifier] = Field(min_length=1)


class _Summary(_Context):
    version: Literal["result-bundle-v1"] = Field(alias="schema")
    value: _Number
    precision: _Precision
    measurements_sha256: Digest | None


@dataclass(frozen=True)
class IntervalMeasurement:
    interval_id: str
    value: str


@dataclass(frozen=True)
class ResultBundle:
    status: Literal["blocked", "summary_only", "ready"]
    code: str
    next_step: str
    precision: _Precision | None = None
    value: str | None = field(default=None, repr=False)
    rows: tuple[IntervalMeasurement, ...] = field(default=(), repr=False)


def _blocked(code: str) -> ResultBundle:
    return ResultBundle(
        "blocked",
        code,
        "Check both exports against the reviewed run and retry. Nothing was saved.",
    )


def open_result_bundle(
    binding: BundleBinding, summary: bytes, measurements: bytes | None = None
) -> ResultBundle:
    """The host supplies a reviewed binding independently of the admitted files."""
    if sha256(summary).hexdigest() != binding.summary_sha256:
        return _blocked("summary_mismatch")
    try:
        data = json.loads(summary.decode("utf-8"), object_pairs_hook=_reject_duplicate_fields)
        aggregate = _Summary.model_validate(data)
    except (ValueError, RecursionError):
        return _blocked("invalid_summary")

    keys = set(_Context.model_fields)
    context = binding.model_dump(include=keys)
    if aggregate.model_dump(include=keys) != context:
        return _blocked("binding_mismatch")
    if measurements is None:
        return ResultBundle(
            "summary_only",
            "missing_companion",
            "A summary cannot establish pairs. Obtain the matching CSV with one measurement "
            "per interval and its reviewed summary. Nothing was saved.",
            aggregate.precision,
            aggregate.value,
        )

    if sha256(measurements).hexdigest() != aggregate.measurements_sha256:
        return _blocked("companion_mismatch")
    rows = []
    seen = set()
    try:
        reader = csv.DictReader(
            StringIO(measurements.decode("utf-8-sig"), newline=""), strict=True
        )
        columns = {*context, "interval_id", "value"}
        header = reader.fieldnames or []
        if len(header) != len(columns) or set(header) != columns:
            return _blocked("invalid_measurements")
        for record in reader:
            if None in record or None in record.values():
                return _blocked("invalid_measurements")
            interval = record.pop("interval_id")
            value = record.pop("value")
            if record != context:
                return _blocked("binding_mismatch")
            if not interval:
                return _blocked("missing_key")
            if interval not in binding.intervals:
                return _blocked("unexpected_measurement")
            if interval in seen:
                return _blocked("duplicate_measurement")
            seen.add(interval)
            rows.append(IntervalMeasurement(interval, _VALUE.validate_python(value)))
    except (ValueError, csv.Error):
        return _blocked("invalid_measurements")
    if seen != binding.intervals:
        return _blocked("missing_measurement")
    return ResultBundle(
        "ready",
        "measurements_available",
        "Check both runs against the frozen plan before comparing intervals. Nothing was saved.",
        aggregate.precision,
        aggregate.value,
        tuple(rows),
    )
