import json
from hashlib import sha256

import pytest

from kinelab.result_bundle import BundleBinding, open_result_bundle

SOURCE = "a" * 64
HEADER = "run_id,split,metric_id,unit,revision,source_sha256,interval_id,value\n"
VALIDATION = (
    HEADER
    + f"trial,validation,speed,m/s,r1,{SOURCE},i2,3.126\n"
    + f"trial,validation,speed,m/s,r1,{SOURCE},i1,1.882\n"
).encode()
TEST = (
    HEADER
    + f"trial,test,speed,m/s,r1,{SOURCE},i1,2.0\n"
    + f"trial,test,speed,m/s,r1,{SOURCE},i2,4.0\n"
).encode()


def export(csv=VALIDATION, **changes):
    fields = {
        "schema": "result-bundle-v1",
        "run_id": "trial",
        "split": "validation",
        "metric_id": "speed",
        "unit": "m/s",
        "revision": "r1",
        "source_sha256": SOURCE,
        "value": "2.504",
        "precision": "exact",
        "measurements_sha256": sha256(csv).hexdigest() if csv is not None else None,
    }
    return json.dumps(fields | changes).encode()


def reviewed(summary, split="validation"):
    return BundleBinding(
        run_id="trial",
        split=split,
        metric_id="speed",
        unit="m/s",
        revision="r1",
        source_sha256=SOURCE,
        summary_sha256=sha256(summary).hexdigest(),
        intervals=frozenset({"i1", "i2"}),
    )


def test_rounded_summary_cannot_supply_missing_observations():
    summary = export(None, value="2.5", precision="rounded")
    result = open_result_bundle(reviewed(summary), summary)
    assert result.status == "summary_only"
    assert result.precision == "rounded"
    assert result.rows == ()
    assert "CSV" in result.next_step and "interval" in result.next_step


def test_split_specific_measurements_remain_separate_from_the_summary():
    summary = export()
    result = open_result_bundle(reviewed(summary), summary, VALIDATION)
    assert result.status == "ready"
    assert result.value == "2.504"
    assert {r.interval_id: r.value for r in result.rows} == {"i1": "1.882", "i2": "3.126"}
    second = export(TEST, split="test", value="3")
    assert open_result_bundle(reviewed(second, "test"), second, TEST).status == "ready"
    assert open_result_bundle(reviewed(summary), summary, TEST).code == "companion_mismatch"


def test_same_labels_cannot_substitute_a_changed_rerun():
    rerun = VALIDATION.replace(b"1.882", b"9.882")
    result = open_result_bundle(reviewed(export()), export(rerun), rerun)
    assert result.code == "summary_mismatch"


@pytest.mark.parametrize(
    ("field", "other"),
    [
        ("run_id", "repeat"),
        ("split", "test"),
        ("metric_id", "distance"),
        ("unit", "m"),
        ("revision", "r2"),
        ("source_sha256", "b" * 64),
    ],
)
def test_each_export_must_match_the_reviewed_context(field, other):
    summary = export(**{field: other})
    assert open_result_bundle(reviewed(summary), summary).code == "binding_mismatch"
    original = json.loads(export())[field]
    changed = VALIDATION.replace(original.encode() + b",", other.encode() + b",", 1)
    summary = export(changed)
    assert open_result_bundle(reviewed(summary), summary, changed).code == "binding_mismatch"


@pytest.mark.parametrize(
    ("csv", "code"),
    [
        (VALIDATION.rsplit(b"\n", 2)[0], "missing_measurement"),
        (VALIDATION.replace(b"i2", b"i1"), "duplicate_measurement"),
        (VALIDATION.replace(b"i2", b"i3"), "unexpected_measurement"),
        (VALIDATION.replace(b"i2", b""), "missing_key"),
        (VALIDATION.replace(b"3.126", b"NaN"), "invalid_measurements"),
        (VALIDATION.replace(b"interval_id", b"value"), "invalid_measurements"),
        (VALIDATION + b"\xff", "invalid_measurements"),
        (VALIDATION + b"private/path\n", "invalid_measurements"),
    ],
)
def test_bad_rows_never_release_partial_measurements(csv, code):
    summary = export(csv)
    result = open_result_bundle(reviewed(summary), summary, csv)
    assert result.status == "blocked" and result.code == code
    assert result.rows == () and "private" not in repr(result)


@pytest.mark.parametrize(
    "summary",
    [
        b'{"revision":"r2",' + export()[1:],
        export(precision="unknown"),
        export(value=True),
        export(value="Infinity"),
        export().replace(b'"run_id": "trial",', b""),
        b"[" * 2000,
    ],
)
def test_unreadable_or_ambiguous_summary_cannot_release_measurements(summary):
    result = open_result_bundle(reviewed(summary), summary, VALIDATION)
    assert result.status == "blocked" and result.code == "invalid_summary"


def test_zero_is_an_observation_but_an_empty_value_is_not():
    zero = VALIDATION.replace(b"3.126", b"0")
    summary = export(zero, value="0.941")
    result = open_result_bundle(reviewed(summary), summary, zero)
    assert any(row.value == "0" for row in result.rows)
    empty = VALIDATION.replace(b"3.126", b"")
    summary = export(empty)
    assert open_result_bundle(reviewed(summary), summary, empty).code == "invalid_measurements"
