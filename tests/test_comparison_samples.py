import csv
from pathlib import Path

from kinelab.receipt import parse_receipt, resolve_receipt

DEMO = Path(__file__).parents[1] / "examples" / "verified-run"


def test_sample_outputs_match_their_own_inventory():
    paths = set()
    runs = set()
    for name in ("receipt", "candidate", "alternate"):
        record = parse_receipt((DEMO / f"{name}.json").read_bytes())
        plan, inventory = resolve_receipt(record, DEMO, approved_project="movement")
        assert record.run_id not in runs
        runs.add(record.run_id)
        output = record.outputs[0].path
        assert paths.isdisjoint((record.inventory.path, output))
        paths.update((record.inventory.path, output))
        with (DEMO / output).open(newline="", encoding="utf-8") as rows:
            windows = [row["window"] for row in csv.DictReader(rows)]
        assert windows == sorted(inventory.windows)
        assert (inventory.windows == plan.windows) == (name != "alternate")
