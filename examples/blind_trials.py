"""Print a synthetic rater's view after reopening a temporary study."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from kinelab.assignments import AssignmentProtocol, assign_trials
from kinelab.balance import Example, Quota, Stratum, StudyPlan

RUNS = ("baseline-run", "candidate-run")
RATERS = ("rater-a", "rater-b")
TURN = Stratum("lead", "turn", "subject-a")
STOP = replace(TURN, action="stop")


def protocol():
    plan = StudyPlan((Quota(TURN, 2, 2), Quota(STOP, 1, 1)), 1, 0, 0, "exact")
    examples = tuple(
        Example(cell, group, f"{i:064x}", 1, f"source-{i}")
        for i, (cell, group) in enumerate(
            ((cell, group) for cell in (TURN, TURN, STOP) for group in ("study", "control")), 1
        )
    )
    return AssignmentProtocol("study-one", plan, examples, RATERS, 42, *RUNS)


if __name__ == "__main__":
    draft = protocol()
    approval = draft.protocol_sha256
    with TemporaryDirectory() as folder:

        def reopen():
            return assign_trials(
                Path(folder), draft, approved_sha256=approval, receipt_ids=RUNS
            ).trials_for(RATERS[0])

        first = reopen()
        current = reopen()
        if first != current:
            raise RuntimeError("The saved sequence changed.")
        print(json.dumps(current, indent=2))
