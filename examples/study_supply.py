"""Inspect two synthetic study groups without creating assignments."""

import argparse
import asyncio

from kinelab.balance import Example, Quota, Stratum, StudyPlan
from kinelab.supply_report import supply_report


def sample():
    lead = Stratum("lead", "turn", "figure-a")
    follow = Stratum("follow", "stop", "figure-b")
    plan = StudyPlan((Quota(lead, 8, 5), Quota(follow, 2, 2)), 1, 0.25, 0.5, "block")
    rows = [
        Example(lead, group, f"{n:064x}", n, f"clip-{n}")
        for group in ("study", "control")
        for n in (1, 2)
    ]
    return supply_report(plan, rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    report = sample()
    if args.serve:
        from kinelab.supply_report import serve

        asyncio.run(serve(report, lambda: True))
    else:
        print(report.model_dump_json() if args.json else report.text())
