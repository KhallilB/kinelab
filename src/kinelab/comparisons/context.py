"""Read display-safe questions from one host-selected, trusted launch file."""

import tomllib
from copy import deepcopy
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from ..decision_view import DecisionRow, decision_view
from ..pairing import Identifier
from ..projects import Selection, resolve_project
from ..review_brief import Resume
from ..review_support import SourceSupport
from ..summary import _bounded_snapshot, _read, pin_comparison_evidence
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


class ReviewConnection:
    """A caller can lose access mid-turn. New grants require a fresh connection."""

    def __init__(
        self,
        launch: Path,
        *,
        measurements: MeasurementReview | None = None,
        resume: Resume | None = None,
    ):
        self._resume = resume
        self._path = launch.absolute()
        self._initial = _load(self._path, resume)
        self._pinned = {
            key: next((e for e in q.evidence if e.revision == q.latest), None)
            for key, q in (self._initial.reviews.items() if self._initial else ())
        }
        self._coverage = self._pin_coverage()
        self._resume_row: DecisionRow | None = None
        self._measurements = self._pin_measurements(measurements)
        self._turn = token_urlsafe(24)
        self._revoked: set[str] = set()

    def _pin_coverage(self):
        scope = self._initial
        if scope is None:
            return None
        evidence = self._pinned.get(scope.selection)
        if not evidence or not evidence.coverage or "coverage" not in evidence.checks:
            return None
        try:
            return pin_comparison_evidence(
                self._path.parent / evidence.coverage.catalog,
                evidence.coverage.alias,
                review=(scope.registry, scope.binding),
            )
        except PermissionError:
            return None

    def _pin_measurements(self, source: MeasurementReview | None) -> MeasurementReview | None:
        scope = self._initial
        if not source or not scope or not self._coverage:
            return None
        plan = source.inputs["plan"]
        preview = source.inputs["preview"]
        if (
            scope.launch_sha256 != sha256(source.launch).hexdigest()
            or scope.binding.project != plan.project
            or source.window_id not in plan.coverage.windows
            or (
                len(plan.coverage.windows) != 1
                and (not source.support or self._resume or source.window_id != scope.selection)
            )
            or {s.interval_id for s in preview.choices.samples} != plan.coverage.windows
            or any(s.seconds != source.offset_seconds for s in preview.choices.samples)
            or any(
                export is None or export.seconds != (source.offset_seconds,)
                for export in (preview.baseline, preview.candidate)
            )
        ):
            return None
        if self._resume:
            request = self._resume.request
            for row in decision_view(**source.inputs).rows:
                if (
                    row.metric_id == request.check_id
                    and row.window_id == request.window_id
                    and row.unit == request.unit
                    and row.preferred == request.preferred
                ):
                    self._resume_row = row
                    break
            else:
                return None
        return replace(source, inputs=deepcopy(source.inputs))

    def inspection_ids(self) -> list[str]:
        if not self._coverage:
            return []
        ids = ["coverage"]
        if self._measurements and self._initial:
            pinned = self._pinned[self._initial.selection]
            for name in pinned.measurements:
                if name in pinned.checks and name not in ids:
                    ids.append(name)
        if self._resume:
            check = self._resume.request.check_id
            return [check] if check != "coverage" and check in ids else []
        return ids

    def _can_resume(self, scope: _Scope) -> bool:
        resume = self._resume
        if not resume:
            return True
        source = self._measurements
        if not (
            source
            and source.window_id == resume.request.window_id
            and source.offset_seconds == 0
            and self.inspection_ids()
        ):
            return False
        evidence = self._pinned[scope.selection]
        try:
            catalog = _bounded_snapshot(
                self._path.parent, evidence.coverage.catalog, _MAX_BYTES
            )
        except ValueError:
            return False
        return (
            catalog.sha256 == resume.request.catalog_sha256
            and self._coverage() == source.inputs["evidence"]
            and resume.allowed()
        )
