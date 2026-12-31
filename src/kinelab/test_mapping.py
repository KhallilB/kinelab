from fractions import Fraction
from hashlib import sha256

import pytest

from kinelab.mapping import MappingError, replay_mapping

PROFILE = b"""schema = "mapping-v1"
source_unit = "cm"
target_unit = "m"
conversion = "cm_to_m"
timebase = {numerator = 1, denominator = 60}

[columns]
interval_id = "clip"
metric_id = "measure"
tick = "frame"
value = "distance"
unit = "units"
"""
CSV = b'clip,measure,frame,distance,units\n"001",stride,4,75,cm\n1,stride,6,12.3,cm\n'
STANDARD = b"""schema = "mapping-v1"
source_unit = "m"
target_unit = "m"
conversion = "identity"
timebase = {numerator = 1, denominator = 30}

[columns]
interval_id = "interval_id"
metric_id = "metric_id"
tick = "tick"
value = "value"
unit = "unit"
"""
PIN = sha256(PROFILE).hexdigest()


def replay(profile=PROFILE, data=CSV):
    return replay_mapping(profile, data, expected_sha256=sha256(profile).hexdigest())


def test_renamed_columns_match_standard_measurements_without_rounding():
    standard = replay(
        STANDARD,
        b"interval_id,metric_id,tick,value,unit\n001,stride,2,0.75,m\n1,stride,3,0.123,m\n",
    )
    renamed = replay()
    assert renamed.rows == standard.rows
    first, second = renamed.rows
    assert (first.interval_id, second.interval_id) == ("001", "1")
    assert first.metric_id == "stride"
    assert first.seconds == Fraction(1, 15)
    assert second.value == Fraction(123, 1000)
    assert second.unit == "m"
    assert renamed.mapping_sha256 == PIN
    assert renamed.schema_sha256 != standard.schema_sha256


@pytest.mark.parametrize(
    "change",
    [
        (b"clip", b"other"),
        (b"distance,", b""),
        (b"distance", b"frame"),
        (b"12.3", b"=SUM(1)"),
        (b"12.3", b"NaN"),
        (b"12.3", b"1e9999999999"),
        (b"stride,6", b"stride,6.5"),
        (b"stride,6", b"=secret,4"),
    ],
)
def test_changed_or_unsafe_csv_leaves_approved_mapping_usable(change):
    with pytest.raises(MappingError) as error:
        replay(data=CSV.replace(*change))
    assert "secret" not in str(error.value)
    assert replay_mapping(PROFILE, CSV, expected_sha256=PIN).mapping_sha256 == PIN


@pytest.mark.parametrize(
    "change",
    [
        (b"mapping-v1", b"mapping-v2"),
        (b'target_unit = "m"', b'target_unit = "mm"'),
        (b'conversion = "cm_to_m"', b'conversion = "identity"'),
        (b'conversion = "cm_to_m"', b'conversion = "value / 100"'),
        (b'source_unit = "cm"', b'command = "secret"'),
        (b"timebase = ", b"other = "),
        (b"denominator = 60", b"denominator = 0"),
        (b'"distance"', b'"=secret"'),
        (b'"distance"', b'"frame"'),
        (b'"distance"', b'"FRAME"'),
    ],
)
def test_ambiguous_or_executable_profile_is_refused(change):
    with pytest.raises(MappingError, match="^invalid_mapping$"):
        replay(PROFILE.replace(*change))


def test_changed_timebase_requires_new_approval():
    with pytest.raises(MappingError, match="^stale_mapping$"):
        replay_mapping(PROFILE.replace(b"60", b"30"), CSV, expected_sha256=PIN)


def test_late_unit_swap_reports_only_the_profile_field():
    with pytest.raises(MappingError, match="^unit_mismatch$") as error:
        replay(data=CSV.replace(b"12.3,cm", b"12.3,m"))
    assert (error.value.row, error.value.field) == (3, "unit")


def test_duplicate_measurement_uses_exact_time_and_both_text_ids():
    profile = PROFILE.replace(b"1, denominator = 60", b"1001, denominator = 30000")
    data = b"clip,measure,frame,distance,units\n0001,001,4,75,cm\n"
    with pytest.raises(MappingError, match="^duplicate_measurement$") as error:
        replay(profile, data + b"0001,001,04,76,cm\n")
    assert error.value.row == 3

    distinct = replay(profile, data + b"1,001,04,76,cm\n0001,1,04,77,cm\n0001,001,5,78,cm\n")
    assert len(distinct.rows) == 4
    assert distinct.rows[0].seconds == Fraction(1001, 7500)


def test_replay_keeps_the_checked_profile_for_comparison_only():
    table = replay()
    profile = table.profile
    assert profile.columns.value == "distance"
    assert (profile.timebase.numerator, profile.timebase.denominator) == (1, 60)
    assert (profile.source_unit, profile.target_unit, profile.conversion) == (
        "cm",
        "m",
        "cm_to_m",
    )
    assert "distance" not in repr(table)
