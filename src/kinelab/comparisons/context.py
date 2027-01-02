"""Read display-safe questions from one host-selected, trusted launch file."""

import tomllib
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from ..pairing import Identifier
from ..projects import Selection, resolve_project
from ..review_brief import Resume
from ..review_support import SourceSupport
from ..summary import _bounded_snapshot, _read
from ..workspace import Key, Review, Workspace
from ..workspace_context import ReviewGrants, workspace_context

_Revision = Annotated[Identifier, Field(max_length=64)]
_Filename = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,127}$")]
MAX_ADVICE = 500
_MAX_BYTES = 1024 * 1024


class _CoverageBinding(BaseModel, strict=True, extra="forbid", hide_input_in_errors=True):
    catalog: _Filename
    alias: Key
    include_runs: bool = False


class _Evidence(BaseModel, strict=True, extra="forbid", hide_input_in_errors=True):
    revision: _Revision
    sample: int = Field(ge=0, le=2**53 - 1)
    unit: Literal["tick", "frame"]
    completeness: Literal["complete", "incomplete"]
    measurements: list[Key] = Field(max_length=16)
    checks: list[Key] = Field(max_length=16)
    coverage: _CoverageBinding | None = None

    @model_validator(mode="after")
    def check_export(self) -> Self:
        if self.completeness == "incomplete" and (
            self.measurements or self.checks != ["coverage"]
        ):
            raise ValueError("invalid_incomplete_export")
        return self


class _Question(Review):
    latest: _Revision
    evidence: list[_Evidence] = Field(max_length=256)

    @model_validator(mode="after")
    def unique_revisions(self) -> Self:
        if len({item.revision for item in self.evidence}) != len(self.evidence):
            raise ValueError("duplicate_revision")
        return self


class _Launch(BaseModel, strict=True, extra="forbid", hide_input_in_errors=True):
    version: Literal["review-launch-v1", "review-launch-v2"] = Field(alias="schema")
    registry: _Filename
    project: Key
    policy_version: _Revision
    selection: Key
    permitted_reviews: list[Key] = Field(max_length=256)
    providers: list[Key] = Field(max_length=16)
    reviews: list[_Question] = Field(max_length=256)


@dataclass(frozen=True)
class MeasurementReview:
    """The host approves one launch and one scored coordinate for both runs."""

    launch: bytes
    window_id: str
    offset_seconds: Fraction
    inputs: dict
    support: SourceSupport | None = None


@dataclass(frozen=True)
class _Scope:
    launch_sha256: str
    registry: Path
    binding: Selection
    selection: str
    reviews: dict[str, _Question]


def _load(path: Path, resume: Resume | None = None) -> _Scope | None:
    if resume and not resume.allowed():
        return None
    try:
        data, launch_snapshot = _read(path.parent, path.name, _MAX_BYTES)
        if resume and launch_snapshot.sha256 != resume.request.launch_sha256:
            return None
        launch = _Launch.model_validate(tomllib.loads(data.decode()))
        if launch.version == "review-launch-v1" and any(
            e.coverage for q in launch.reviews for e in q.evidence
        ):
            return None
        registry = path.parent / launch.registry
        registry_snapshot = _bounded_snapshot(path.parent, launch.registry, _MAX_BYTES)
        selection = resolve_project(
            registry, {"project": launch.project, "capability": "coverage"}
        )
        if selection.policy_version != launch.policy_version:
            return None
        workspace = Workspace(
            schema="workspace-v1",
            project=launch.project,
            capabilities=list(dict.fromkeys(q.capability for q in launch.reviews)),
            reviews=[
                Review(id=q.id, label=q.label, capability=q.capability) for q in launch.reviews
            ],
        )
        preview = workspace_context(
            registry,
            selection,
            workspace,
            grants=ReviewGrants(selection, frozenset(launch.permitted_reviews)),
            providers=set(launch.providers),
        )
        for snapshot in (registry_snapshot, launch_snapshot):
            if _bounded_snapshot(path.parent, snapshot.path, _MAX_BYTES) != snapshot:
                return None
        allowed = {review["id"] for review in preview["reviews"]}
        if resume:
            allowed.intersection_update({launch.selection})
        return _Scope(
            launch_snapshot.sha256,
            registry,
            selection,
            launch.selection,
            {q.id: q for q in launch.reviews if q.id in allowed},
        )
    except (OSError, ValueError, RecursionError):
        return None
