from .pairing import Comparison


def next_step(result: Comparison) -> str:
    if result.status == "matched":
        return "The lists match. Verify the source files before comparing scores."
    if result.baseline.missing or result.candidate.missing:
        return "Restore the missing intervals or rerun the incomplete test."
    return "Check the extra intervals and changed fields against the original plan."
