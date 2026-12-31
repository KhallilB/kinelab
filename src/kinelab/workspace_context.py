from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path

from .projects import Selection, resolve_project
from .workspace import Workspace


@dataclass(frozen=True)
class ReviewGrants:
    selection: Selection
    review_ids: frozenset[str]


def workspace_context(
    registry: Path,
    selection: Selection,
    workspace: Workspace,
    *,
    grants: ReviewGrants,
    providers: AbstractSet[str],
) -> dict:
    """The host supplies the active selection, trusted workspace and current grants."""
    if workspace.project != selection.project or grants.selection != selection:
        raise PermissionError("unavailable")
    current = resolve_project(
        registry, {"project": selection.project, "capability": selection.capability}
    )
    if current != selection:
        raise PermissionError("unavailable")

    reviews = [
        review
        for review in workspace.reviews
        if review.capability == current.capability
        and review.capability in providers
        and review.id in grants.review_ids
    ]
    return workspace.model_copy(
        update={"reviews": reviews, "capabilities": [current.capability] if reviews else []}
    ).preview()
