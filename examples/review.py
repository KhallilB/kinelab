"""Render the four approved questions for the synthetic locomotion example."""

from pathlib import Path

from kinelab.projects import Selection
from kinelab.review_page import review_page
from kinelab.workspace import Review, Workspace
from kinelab.workspace_context import ReviewGrants

QUESTIONS = {
    "plan": (
        "Which movements belong in the test?",
        (
            "Open plan.toml and read the list of intervals. Keep the walk, turn and stop "
            "in the plan when you check each run."
        ),
    ),
    "original": (
        "Does the original run cover the whole plan?",
        (
            "Compare baseline.toml with plan.toml. The order can change. Check that every "
            "planned interval appears once and that the test group is the same."
        ),
    ),
    "candidate": (
        "Which interval is missing from the new run?",
        (
            "Compare partial.toml with plan.toml to find the gap. Retry with candidate.toml "
            "and check that the missing count drops to zero."
        ),
    ),
    "scorer": (
        "Did both runs use the same scoring tool?",
        (
            "Compare evaluator_sha256 in both runs with the value in the plan. Matching "
            "values still need a separate check against the actual scoring tool."
        ),
    ),
}


def render() -> str:
    registry = Path(__file__).resolve().with_name("review.toml")
    # The sample grants apply only to the original project root and policy.
    selection = Selection(
        "movement", "coverage", registry.parent / "locomotion-demo", "demo-v1"
    )
    workspace = Workspace(
        schema="workspace-v1",
        project=selection.project,
        capabilities=["coverage"],
        reviews=[
            Review(id=key, label=label, capability="coverage")
            for key, (label, _) in QUESTIONS.items()
        ],
    )
    return review_page(
        registry,
        selection,
        workspace,
        grants=ReviewGrants(selection, frozenset(QUESTIONS)),
        providers={"coverage"},
        guidance={(selection, key): text for key, (_, text) in QUESTIONS.items()},
    )


if __name__ == "__main__":
    print(render())
