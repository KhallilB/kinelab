"""Replay an approved local profile against bytes admitted by the host."""

import csv
import json
import re
import tomllib
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from typing import Literal, Self

from pydantic import BaseModel, Field, TypeAdapter, model_validator

from .observed_motion import MetricUnit, Timebase
from .pairing import Identifier


class MappingError(ValueError):
    def __init__(self, code: str, row: int | None = None, field: str | None = None):
        super().__init__(code)
        self.row = row
        self.field = field


@dataclass(frozen=True)
class Measurement:
    interval_id: str
    metric_id: str
    seconds: Fraction
    value: Fraction
    unit: MetricUnit


@dataclass(frozen=True)
class MappedTable:
    mapping_sha256: str
    schema_sha256: str
    rows: tuple[Measurement, ...] = field(repr=False)
    profile: "MappingProfile | None" = field(default=None, repr=False, compare=False)


class _Columns(BaseModel, strict=True, frozen=True, extra="forbid"):
    interval_id: Identifier
    metric_id: Identifier
    tick: Identifier
    value: Identifier
    unit: Identifier

    @model_validator(mode="after")
    def distinct_aliases(self) -> Self:
        names = self.model_dump().values()
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("duplicate_column")
        return self


class MappingProfile(BaseModel, strict=True, frozen=True, extra="forbid"):
    version: Literal["mapping-v1"] = Field(alias="schema")
    source_unit: MetricUnit
    target_unit: MetricUnit
    conversion: Literal["identity", "cm_to_m"]
    timebase: Timebase
    columns: _Columns

    @model_validator(mode="after")
    def compatible_units(self) -> Self:
        if self.conversion == "identity" and self.source_unit != self.target_unit:
            raise ValueError("unit_mismatch")
        if self.conversion == "cm_to_m" and (self.source_unit, self.target_unit) != ("cm", "m"):
            raise ValueError("unit_mismatch")
        return self


_ID = TypeAdapter(Identifier)


def _measurement(profile: MappingProfile, cells: dict[str, str], row: int) -> Measurement:
    for name in ("interval_id", "metric_id"):
        try:
            _ID.validate_python(cells[name])
        except ValueError:
            raise MappingError("invalid_identifier", row, name) from None
    if cells["unit"] != profile.source_unit:
        raise MappingError("unit_mismatch", row, "unit")
    if not re.fullmatch(r"-?[0-9]+", cells["tick"]):
        raise MappingError("invalid_tick", row, "tick")
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", cells["value"]):
        raise MappingError("invalid_value", row, "value")
    try:
        tick = int(cells["tick"])
        value = Fraction(cells["value"])
    except ValueError:
        raise MappingError("invalid_number", row) from None
    clock = profile.timebase
    return Measurement(
        interval_id=cells["interval_id"],
        metric_id=cells["metric_id"],
        seconds=Fraction(tick * clock.numerator, clock.denominator),
        value=value / 100 if profile.conversion == "cm_to_m" else value,
        unit=profile.target_unit,
    )


def replay_mapping(profile: bytes, approved_csv: bytes, *, expected_sha256: str) -> MappedTable:
    """The host supplies the independently approved SHA-256 of the exact TOML bytes."""
    digest = sha256(profile).hexdigest()
    if digest != expected_sha256:
        raise MappingError("stale_mapping")
    try:
        mapping = MappingProfile.model_validate(tomllib.loads(profile.decode("utf-8")))
    except (ValueError, RecursionError):
        raise MappingError("invalid_mapping") from None

    aliases = mapping.columns.model_dump()
    row = 1
    rows = {}
    try:
        records = csv.reader(
            StringIO(approved_csv.decode("utf-8-sig", errors="surrogateescape"), newline=""),
            strict=True,
        )
        header = next(records, [])
        if any(re.search(r"[\udc80-\udcff]", name) for name in header):
            raise MappingError("invalid_encoding", row, "header")
        if len(header) != len(aliases) or set(header) != set(aliases.values()):
            raise MappingError("schema_changed", row)
        indices = {name: header.index(alias) for name, alias in aliases.items()}
        row += 1
        for record in records:
            if len(record) != len(header):
                raise MappingError("wrong_width", row)
            cells = {name: record[index] for name, index in indices.items()}
            for name, cell in cells.items():
                if re.search(r"[\udc80-\udcff]", cell):
                    raise MappingError("invalid_encoding", row, name)
            measurement = _measurement(mapping, cells, row)
            key = (measurement.interval_id, measurement.metric_id, measurement.seconds)
            if key in rows:
                raise MappingError("duplicate_measurement", row)
            rows[key] = measurement
            row += 1
    except csv.Error:
        raise MappingError("malformed_csv", row) from None
    if not rows:
        raise MappingError("missing_record", row)
    schema = json.dumps(sorted(header), separators=(",", ":")).encode()
    return MappedTable(
        digest, sha256(schema).hexdigest(), tuple(rows.values()), profile=mapping
    )
