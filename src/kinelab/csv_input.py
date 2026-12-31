"""Read-only preview of an admitted measurement export."""

import csv
import re
from collections.abc import Callable, Iterator
from io import BytesIO, TextIOWrapper

from .admission import Admission, AdmissionError, Inventory

_REQUIRED = ("interval_id", "metric_id", "value")
_PROFILE = (*_REQUIRED, "unit")
_SAMPLE_SIZE = 5
REAPPROVAL = (
    "Ask the operator to approve the corrected CSV and update the catalog before retrying."
)


def preview_csv(gate: Admission, inventory: Inventory, reader: Callable[[str], bytes]) -> dict:
    if inventory.purpose != "preview" or len(inventory.required) != 1:
        raise AdmissionError("invalid_request")
    (data,) = gate.use(inventory, reader)
    # Preserve bad bytes until their logical CSV row is known.
    with TextIOWrapper(
        BytesIO(data), "utf-8-sig", errors="surrogateescape", newline=""
    ) as stream:
        return _preview(csv.reader(stream, strict=True))


def _invalid(code: str, row: int, field: str, correction: str) -> dict:
    step = f"{correction} {REAPPROVAL}"
    return {
        "status": "invalid",
        "code": code,
        "row": row,
        "field": field,
        "next_step": step,
        "message": f"CSV preview stopped at row {row}, {field}. Nothing was saved. {step}",
    }


def _header_error(header: list[str]) -> dict | None:
    seen = {}
    for index, name in enumerate(header, 1):
        if not name.strip():
            return _invalid("missing_header", 1, f"column {index}", "Name the column.")
        key = name.strip().casefold()
        if key in seen:
            field = name if name in _PROFILE else f"column {index}"
            return _invalid("duplicate_header", 1, field, "Give each column a unique name.")
        seen[key] = index
    for name in _REQUIRED:
        if name not in header:
            correction = f"Add a column named {name}."
            if name in seen:
                correction = f"Rename column {seen[name]} to {name}."
            return _invalid("missing_header", 1, name, correction)
    return None


def _field(header: list[str], index: int) -> str:
    if index < len(header) and header[index] in _PROFILE:
        return header[index]
    return f"column {index + 1}"


def _record_error(
    record: list[str], row: int, header: list[str], columns: dict[str, int]
) -> dict | None:
    if len(record) != len(header):
        index = min(len(record), len(header))
        field = _field(header, index)
        return _invalid("wrong_width", row, field, f"Provide exactly {len(header)} fields.")
    for name in _REQUIRED:
        if not record[columns[name] - 1].strip():
            return _invalid("missing_value", row, name, f"Fill in {name}.")
    return None


def _preview(records: Iterator[list[str]]) -> dict:
    row = 1
    sample = set()
    header = []
    try:
        for record in records:
            for index, cell in enumerate(record):
                if re.search(r"[\udc80-\udcff]", cell):
                    field = _field(header, index)
                    return _invalid("invalid_encoding", row, field, "Export the file as UTF-8.")
            if row == 1:
                if error := _header_error(record):
                    return error
                header = record
                columns = {name: header.index(name) + 1 for name in _PROFILE if name in header}
            else:
                if error := _record_error(record, row, header, columns):
                    return error
                if row <= _SAMPLE_SIZE + 1:
                    sample.add(record[columns["interval_id"] - 1])
            row += 1
    except csv.Error:
        return _invalid("malformed_csv", row, "record", "Check quoting and field length.")

    if row == 1:
        return _invalid("missing_header", 1, "header", "Add interval_id, metric_id and value.")
    if row == 2:
        return _invalid("missing_record", 2, "record", "Add at least one measurement.")
    return _summary(row - 2, columns, len(header) - len(columns), len(sample))


def _summary(rows: int, columns: dict[str, int], unmapped: int, distinct: int) -> dict:
    sampled = min(rows, _SAMPLE_SIZE)

    def counted(n: int, noun: str) -> str:
        return f"{n} {noun}" if n == 1 else f"{n} {noun}s"

    mappings = ", ".join(f"{name} in column {number}" for name, number in columns.items())
    step = "Confirm the column mapping, interval IDs, units and timing before import."
    return {
        "status": "preview",
        "code": "csv_preview",
        "rows": rows,
        "columns": columns,
        "unmapped_columns": unmapped,
        "sample_rows": sampled,
        "sample_distinct_intervals": distinct,
        "next_step": step,
        "message": (
            f"CSV preview. Checked {counted(rows, 'data row')}. Nothing was saved. "
            f"Suggested fields include {mappings}. Unmapped columns total {unmapped}. "
            f"The sample covers {counted(sampled, 'row')} with "
            f"{counted(distinct, 'distinct interval ID')}. {step}"
        ),
    }
