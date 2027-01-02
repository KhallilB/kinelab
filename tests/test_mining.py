import sqlite3
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

from kinelab.admission import AdmissionError, Policy, Source
from kinelab.mining import MiningJob

mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="requires the macOS sandbox",
)
window = run_path(str(Path(__file__).with_name("test_pool.py")))["window"]


def row(key, source="take", start=0, hidden=False, floor=1):
    sample = window(source, start)
    partner = sample.visibility[0].model_copy(update={"actor": "b", "visible": not hidden})
    readings = tuple(
        item.model_copy(update={"actor": "b", "value": floor if item.family == "floor" else 1})
        for item in sample.readings
    )
    pair = sample.model_copy(
        update={
            "plan": sample.plan.model_copy(update={"actors": ("a", "b")}),
            "visibility": (*sample.visibility, partner),
            "readings": (*sample.readings, *readings),
        }
    )
    return f"{key}\t{pair.model_dump_json()}\n".encode()


@pytest.fixture
def exports():
    return {
        "take": row("good")
        + row("hidden", start=10, hidden=True)
        + row("bad", start=20, floor=8),
        "repeat": row("again", source="repeat"),
    }


def submit(exports, minimums, frames=30):
    people = frozenset({"a", "b"})
    sources = tuple(
        Source(name, sha256(data).hexdigest(), frozenset({"train"}), people, "train", ())
        for name, data in exports.items()
    )
    policy = [Policy("v1", people, sources)]
    job = MiningJob(
        lambda: policy[0],
        lambda name: sha256(exports[name]).hexdigest(),
        groups={name: "capture" for name in exports},
        frame_counts={name: frames for name in exports},
        minimums=minimums,
    )
    return job, policy


@mac
def test_report_exposes_eligible_intervals_and_missing_families(exports):
    targets = {"turn": 2, "walk": 1}
    job, _ = submit(exports, targets)
    targets.clear()
    report = job.run(exports.__getitem__)
    (eligible,) = report.windows
    assert (eligible.source, eligible.plan.start_frame, eligible.plan.end_frame) == (
        "take",
        0,
        10,
    )
    turn, walk = report.families
    assert (turn.usable, turn.quality_excluded, turn.duplicates, turn.shortage) == (1, 2, 1, 1)
    assert walk.family == "walk" and walk.shortage == 1
    assert report.inventory is None
    assert [(item.interval, item.outcome) for item in report.intervals] == [
        ("good", "eligible"),
        ("hidden", "quality_excluded"),
        ("bad", "quality_excluded"),
        ("again", "duplicate"),
    ]
    for item in report.intervals:
        assert item.digest == sha256(exports[item.window.source]).hexdigest()


@mac
def test_complete_inventory_contains_only_distinct_approved_windows(exports):
    job, _ = submit(exports, {"turn": 1})
    result = job.run(exports.__getitem__)
    assert result.inventory.windows == result.windows
    assert len(result.windows) == 1 and result.inventory.families == result.families


def test_revoking_second_source_while_queued_prevents_all_media_reads(exports):
    job, policy = submit(exports, {"turn": 1})
    first, second = policy[0].sources
    policy[0] = replace(policy[0], sources=(first, replace(second, purposes=frozenset())))
    with pytest.raises(AdmissionError):
        job.run(lambda name: pytest.fail("read before rechecking all sources"))


@mac
def test_source_time_outside_approved_recording_blocks_inventory(exports):
    job, _ = submit(exports, {"turn": 1}, frames=29)
    with pytest.raises(ValueError, match="invalid_source_time"):
        job.run(exports.__getitem__)


@mac
@pytest.mark.parametrize("when", ["queued", "during_extract"])
def test_all_digests_checked_before_first_read_and_again_before_return(exports, when):
    job, _ = submit(exports, {"turn": 2})
    if when == "queued":
        exports["repeat"] = b"changed"

    def read(name):
        if when == "queued":
            pytest.fail("read a different source despite stale inventory")
        if name == "repeat":
            exports["take"] = b"changed"
        return exports[name]

    with pytest.raises(AdmissionError, match="stale_input"):
        job.run(read)


@mac
def test_source_errors_do_not_expose_reader_details(exports):
    job, _ = submit(exports, {"turn": 1})

    def failed_reader(name):
        raise sqlite3.OperationalError("untrusted source details")

    with pytest.raises(AdmissionError, match="^unavailable_input$"):
        job.run(failed_reader)
