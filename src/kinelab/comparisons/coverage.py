"""Rebuild coverage for both verified receipts without storing client state."""

from ..summary import ComparisonEvidence

COVERAGE_LIMITATION = "Coverage alone cannot establish motion quality."


def run_summaries(evidence: ComparisonEvidence) -> dict:
    summary = evidence.summary
    coverage = summary.coverage
    if coverage is None or evidence.receipt_digests is None:
        raise ValueError("unverified_comparison")
    runs: dict = {
        "schema": "run-summaries-v1",
        "status": summary.status,
        "code": summary.code,
        "unit": "intervals",
        "scope": "Each run against the same frozen plan.",
        "limitation": COVERAGE_LIMITATION,
        "next_step": summary.next_step,
    }
    for role, digest in zip(("baseline", "candidate"), evidence.receipt_digests, strict=True):
        difference = getattr(coverage, role)
        runs[role] = {
            "receipt_sha256": digest,
            "expected": coverage.expected,
            "covered": coverage.expected - difference.missing,
            **difference.model_dump(mode="json"),
        }
    return runs
