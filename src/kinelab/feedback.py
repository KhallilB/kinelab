from .pairing import Comparison


def next_step(result: Comparison) -> str:
    if result.status == "matched":
        return "Both runs match the plan. Verify the source files before comparing scores."
    if result.baseline.missing or result.candidate.missing:
        return "Restore the missing intervals or rerun the incomplete test."
    return "Check any extra intervals or changed fields against the plan."
