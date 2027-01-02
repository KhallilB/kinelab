from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.mapping import MappingError, replay_mapping
from kinelab.parquet import replay_parquet

PROFILE = (Path(__file__).parents[1] / "examples/csv-preview/distance.toml").read_bytes()
PIN = sha256(PROFILE).hexdigest()
CSV = b"clip,measure,frame,distance,units\n001,stride,4,75,cm\n1,stride,6,12.3,cm\n"


def part(tmp_path, values="'001', 'stride', 4, 75, 'cm'"):
    duckdb = pytest.importorskip("duckdb")
    path = tmp_path / "sample.parquet"
    with duckdb.connect() as db:
        db.execute(
            f"COPY (SELECT * FROM (VALUES ({values})) "
            "AS t(clip, measure, frame, distance, units)) TO ? (FORMAT PARQUET)",
            [str(path)],
        )
    return path.read_bytes()


def pins(parts):
    return tuple(sha256(data).hexdigest() for data in parts)


def replay(*parts):
    return replay_parquet(PROFILE, parts, expected_sha256=PIN, expected_parts=pins(parts))


def test_two_parts_match_csv_ids_exact_sample_times_and_units(tmp_path):
    first = part(tmp_path)
    second = part(tmp_path, "'1', 'stride', 6, 12.3, 'cm'")
    assert replay(first, second) == replay_mapping(PROFILE, CSV, expected_sha256=PIN)


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ("'1', 'stride', 6, 12.3::DOUBLE, 'cm'", "incompatible_type"),
        ("'1', 'stride', 6, 12.3, 'm'", "unit_mismatch"),
        ("1, 'stride', 6, 12.3, 'cm'", "incompatible_type"),
        ("'1', 'stride', TIMESTAMP '2000-01-01', 12.3, 'cm'", "incompatible_type"),
        ("'001', 'stride', 4, 12.3, 'cm'", "duplicate_measurement"),
    ],
)
def test_bad_second_part_refuses_whole_table(tmp_path, values, code):
    with pytest.raises(MappingError, match=f"^{code}$"):
        replay(part(tmp_path), part(tmp_path, values))


def test_missing_or_changed_partition_invalidates_inventory(tmp_path):
    first = part(tmp_path)
    expected = pins((first, b"second"))
    for parts in [(first,), (first, b"changed")]:
        with pytest.raises(MappingError, match="^stale_input$"):
            replay_parquet(PROFILE, parts, expected_sha256=PIN, expected_parts=expected)


def test_corrupt_partition_returns_no_rows_or_vendor_diagnostics(tmp_path):
    with pytest.raises(MappingError, match="^invalid_parquet$"):
        replay(part(tmp_path), b"broken")


@pytest.mark.parametrize("location", ["https://invalid.example/a.parquet", "*.parquet"])
def test_locations_are_never_sent_to_duckdb(location, monkeypatch):
    duckdb = pytest.importorskip("duckdb")
    monkeypatch.setattr(duckdb, "connect", lambda **kw: pytest.fail("unexpected connection"))
    with pytest.raises(MappingError, match="^invalid_request$"):
        replay_parquet(PROFILE, (location,), expected_sha256=PIN, expected_parts=(PIN,))


def test_null_has_same_row_and_field_as_empty_csv_cell(tmp_path):
    second = part(tmp_path, "'1', 'stride', 6, NULL::DECIMAL, 'cm'")
    with pytest.raises(MappingError) as csv_error:
        replay_mapping(PROFILE, CSV.replace(b"12.3", b""), expected_sha256=PIN)
    with pytest.raises(MappingError) as parquet_error:
        replay(part(tmp_path), second)
    expected = csv_error.value
    actual = parquet_error.value
    assert (str(actual), actual.row, actual.field) == (
        str(expected),
        expected.row,
        expected.field,
    )


def test_stale_profile_never_decodes_parts():
    parts = (b"broken",)
    with pytest.raises(MappingError, match="^stale_mapping$"):
        replay_parquet(PROFILE + b" ", parts, expected_sha256=PIN, expected_parts=pins(parts))


@pytest.mark.parametrize("value", ["0.0000001", "0.0000000", "-0.0000001"])
def test_small_decimals_match_fixed_point_csv(tmp_path, value):
    data = part(tmp_path, f"'001', 'stride', 4, {value}::DECIMAL(38,7), 'cm'")
    csv = f"clip,measure,frame,distance,units\n001,stride,4,{value},cm\n".encode()
    assert replay(data) == replay_mapping(PROFILE, csv, expected_sha256=PIN)


def test_distance_sample_checks_both_formats(capsys):
    import runpy

    pytest.importorskip("duckdb")
    example = Path(__file__).parents[1] / "examples/compare_formats.py"
    runpy.run_path(str(example), run_name="__main__")
    assert (
        capsys.readouterr().out == "CSV and Parquet agree. Clip 001 at 1/20 s measured 3/4 m.\n"
    )
