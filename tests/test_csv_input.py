import json
from hashlib import sha256

import pytest

from kinelab.admission import Admission, AdmissionError, Policy, Source
from kinelab.csv_input import preview_csv

HEADER = b"interval_id,metric_id,value\n"


def admitted(data, purpose="preview"):
    source = Source(
        "synthetic-source",
        sha256(data).hexdigest(),
        frozenset({purpose}),
        frozenset({"actor"}),
        "demo",
        (),
    )
    policy = Policy("v1", source.participants, (source,))
    gate = Admission(lambda: policy, lambda _: source.sha256)
    return gate, gate.approve((source.id,), purpose, "demo")


def preview(data):
    return preview_csv(*admitted(data), lambda _: data)


def test_preview_preserves_quoted_ids_and_only_reports_candidate_columns():
    data = (
        b'\xef\xbb\xbf"metric_id",secret-header,interval_id,value,unit\r\n'
        b'"secret-metric","a,b","001",3,cm\r\n'
        b'"secret-metric","two\nlines","1",5,cm\r\n'
    )
    result = preview(data)
    assert result["status"] == "preview"
    assert result["columns"] == {"metric_id": 1, "interval_id": 3, "value": 4, "unit": 5}
    assert result["rows"] == result["sample_distinct_intervals"] == 2
    assert result["unmapped_columns"] == 1
    assert result["next_step"] in result["message"]
    assert "secret" not in json.dumps(result)
    assert "001" not in json.dumps(result)


def test_preview_bounds_sample_but_checks_final_row():
    data = HEADER + b"secret,pace,1\n" * 500
    result = preview(data)
    assert result["rows"] == 500
    assert result["sample_rows"] == 5
    assert result["sample_distinct_intervals"] == 1
    late = preview(data + b'secret,pace,"oops')
    assert late["status"] == "invalid"
    assert late["row"] == 502
    assert late["code"] == "malformed_csv"
    assert "columns" not in late
    assert "secret" not in json.dumps(late)


@pytest.mark.parametrize(
    "data, code, row, field",
    [
        (b"", "missing_header", 1, "header"),
        (b"interval_id,metric_id,value,value\n", "duplicate_header", 1, "value"),
        (b"interval_id,metric_id,value,secret,secret\n", "duplicate_header", 1, "column 5"),
        (b"interval_id,value\n", "missing_header", 1, "metric_id"),
        (HEADER, "missing_record", 2, "record"),
        (HEADER + b"secret,pace\n", "wrong_width", 2, "value"),
        (HEADER + b"secret,pace,4,5\n", "wrong_width", 2, "column 4"),
        (HEADER + b"secret, ,4\n", "missing_value", 2, "metric_id"),
        (HEADER + b"secret,pace,\xff\n", "invalid_encoding", 2, "value"),
    ],
)
def test_invalid_preview_returns_safe_correction(data, code, row, field):
    result = preview(data)
    assert result["status"] == "invalid"
    assert (result["code"], result["row"], result["field"]) == (code, row, field)
    assert result["next_step"] in result["message"]
    assert field in result["message"]
    assert str(row) in result["message"]
    assert "secret" not in json.dumps(result)


def test_other_purposes_cannot_authorize_preview():
    calls = []
    with pytest.raises(AdmissionError):
        preview_csv(*admitted(HEADER, "train"), calls.append)
    assert not calls


def test_changed_bytes_are_refused_before_parsing():
    with pytest.raises(AdmissionError, match="stale_input"):
        preview_csv(*admitted(HEADER), lambda _: b"changed")


def test_near_match_renames_existing_header_without_creating_duplicate():
    data = b"interval_id,metric_id,Value\n001,pace,4\n"
    result = preview(data)
    assert "Rename column 3 to value" in result["next_step"]
    assert result["next_step"] in result["message"]
    assert preview(data.replace(b"Value", b"value"))["status"] == "preview"


def test_late_bad_byte_identifies_safe_field():
    data = HEADER + b"001,pace,4\n" * 500 + b"001,secret\xff,4\n"
    result = preview(data)
    assert (result["row"], result["field"]) == (502, "metric_id")
    assert "metric_id" in result["message"]
    assert "secret" not in json.dumps(result)
