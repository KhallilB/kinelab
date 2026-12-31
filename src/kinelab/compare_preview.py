"""Preview two admitted exports against one explicit frozen cohort."""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from .admission import Admission, AdmissionError
from .mapping import MappedTable, MappingError, MappingProfile, Measurement, replay_mapping
from .observed_motion import MetricDeclaration, MetricUnit
from .pairing import Comparison, Coverage, Digest, Identifier, compare
from .workspace import Key

type Role = Literal["baseline", "candidate"]
type Status = Literal["matched", "blocked", "invalid", "denied", "stale"]
type SampleKey = tuple[str, str, Fraction]


class ExportChoice(
    BaseModel,
    frozen=True,
    strict=True,
    extra="forbid",
    hide_input_in_errors=True,
    revalidate_instances="always",
):
    source_id: Identifier
    mapping_id: Identifier
    source_sha256: Digest
    dataset_sha256: Digest
    evaluator_sha256: Digest


class PlannedSample(
    MetricDeclaration, hide_input_in_errors=True, revalidate_instances="always"
):
    interval_id: Identifier
    seconds: Fraction


def _sample_key(sample: PlannedSample | Measurement) -> SampleKey:
    return sample.interval_id, sample.metric_id, sample.seconds


def _planned_units(samples: tuple[PlannedSample, ...]) -> dict[SampleKey, MetricUnit]:
    return {_sample_key(sample): sample.unit for sample in samples}


class ComparisonPlan(
    BaseModel,
    frozen=True,
    strict=True,
    extra="forbid",
    hide_input_in_errors=True,
    revalidate_instances="always",
):
    project: Key
    plan_id: Identifier
    plan: Coverage
    samples: tuple[PlannedSample, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def explicit_cohort(self) -> Self:
        if {sample.interval_id for sample in self.samples} != self.plan.windows:
            raise ValueError("invalid_planned_windows")
        if len(_planned_units(self.samples)) != len(self.samples):
            raise ValueError("duplicate_planned_sample")
        return self


class ComparisonRequest(ComparisonPlan):
    baseline: ExportChoice
    candidate: ExportChoice

    @model_validator(mode="after")
    def distinct_roles(self) -> Self:
        sources = {self.baseline.source_id, self.candidate.source_id}
        mappings = {self.baseline.mapping_id, self.candidate.mapping_id}
        if len(sources) != 2 or sources & mappings:
            raise ValueError("invalid_export_roles")
        return self


@dataclass(frozen=True, kw_only=True)
class ExportPreview:
    choice: ExportChoice
    profile: MappingProfile
    mapping_sha256: str
    schema_sha256: str
    seconds: tuple[Fraction, ...]
    rows: int
    values_sha256: str | None = None


def measurement_digest(values: Iterable[tuple[str, str, str, Fraction]]) -> str:
    rows = sorted((window, metric, unit, str(value)) for window, metric, unit, value in values)
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True, kw_only=True)
class ComparisonPreview:
    choices: ComparisonRequest
    status: Status
    code: str
    next_step: str
    baseline: ExportPreview | None = None
    candidate: ExportPreview | None = None
    role: Role | None = None
    field: str | None = None
    row: int | None = None
    coverage: Comparison | None = None
    mapping_changes: tuple[str, ...] = ()
    matched_samples: int | None = None
    missing_samples: int | None = None
    excluded_samples: int | None = None


_ROLES: tuple[Role, ...] = ("baseline", "candidate")
_MAPPING_FIELDS = ("columns", "source_unit", "target_unit", "conversion", "timebase")


def _mapping_step(role: Role, error: MappingError) -> str:
    if str(error) == "unit_mismatch":
        return (
            f"Correct the {role} unit to match its approved mapping and have the corrected "
            "export approved before retrying."
        )
    if error.row is None:
        return f"Have the {role} mapping checked and approved again before retrying."
    return f"Have the corrected {role} export approved against its mapping before retrying."


def preview_comparison(
    request: ComparisonRequest,
    *,
    approved_project: str,
    approved_plan: ComparisonPlan,
    gate: Admission,
    read: Callable[[str], bytes],
) -> ComparisonPreview:
    """Preview using the plan the host loaded from its trusted approval record."""
    request = ComparisonRequest.model_validate(request)
    if request.project != approved_project:
        return ComparisonPreview(
            choices=request,
            status="denied",
            code="project_mismatch",
            field="project",
            next_step="Choose the approved project before retrying.",
        )

    if (request.project, request.plan_id, request.plan) != (
        approved_plan.project,
        approved_plan.plan_id,
        approved_plan.plan,
    ) or _planned_units(request.samples) != _planned_units(approved_plan.samples):
        return ComparisonPreview(
            choices=request,
            status="denied",
            code="plan_mismatch",
            field="plan",
            next_step="Restore the approved plan and its sample list before retrying.",
        )

    required = tuple(
        dict.fromkeys(
            (
                request.baseline.source_id,
                request.candidate.source_id,
                request.baseline.mapping_id,
                request.candidate.mapping_id,
            )
        )
    )
    try:
        inventory = gate.approve(required, "preview", request.plan.split)
        digests = {source.id: source.sha256 for source in inventory.sources}
        for role in _ROLES:
            choice = getattr(request, role)
            if choice.source_sha256 != digests[choice.source_id]:
                return ComparisonPreview(
                    choices=request,
                    status="stale",
                    code="source_context_stale",
                    role=role,
                    field="source_sha256",
                    next_step=f"Confirm the {role} dataset and evaluator for the approved export before retrying.",
                )
        contents = dict(zip(required, gate.use(inventory, read), strict=True))
    except AdmissionError as error:
        stale = str(error) in {"stale_policy", "stale_input"}
        return ComparisonPreview(
            choices=request,
            status="stale" if stale else "denied",
            code=str(error),
            next_step="Have both selected exports and mappings approved for this test split before retrying.",
        )

    parsed: dict[Role, MappedTable] = {}
    previews: dict[Role, ExportPreview] = {}
    failure: tuple[Role, MappingError] | None = None
    for role in _ROLES:
        choice = getattr(request, role)
        try:
            table = replay_mapping(
                contents[choice.mapping_id],
                contents[choice.source_id],
                expected_sha256=digests[choice.mapping_id],
            )
        except MappingError as error:
            if failure is None:
                failure = role, error
            continue
        parsed[role] = table
        assert table.profile is not None
        previews[role] = ExportPreview(
            choice=choice,
            profile=table.profile,
            rows=len(table.rows),
            values_sha256=measurement_digest(
                (r.interval_id, r.metric_id, r.unit, r.value) for r in table.rows
            ),
            mapping_sha256=table.mapping_sha256,
            schema_sha256=table.schema_sha256,
            seconds=tuple(sorted({row.seconds for row in table.rows})),
        )

    if failure is not None:
        role, error = failure
        return ComparisonPreview(
            choices=request,
            status="invalid",
            code=str(error),
            role=role,
            field=error.field or ("mapping" if error.row is None else "export"),
            row=error.row,
            next_step=_mapping_step(role, error),
            baseline=previews.get("baseline"),
            candidate=previews.get("candidate"),
        )
    return _compare_mapped(request, inventory.split, parsed, previews)


def _actual_coverage(split: str, choice: ExportChoice, table: MappedTable) -> Coverage:
    return Coverage(
        schema="coverage-v1",
        split=split,
        dataset_sha256=choice.dataset_sha256,
        evaluator_sha256=choice.evaluator_sha256,
        windows=sorted({row.interval_id for row in table.rows}),
    )


def _compare_mapped(
    request: ComparisonRequest,
    split: str,
    tables: dict[Role, MappedTable],
    previews: dict[Role, ExportPreview],
) -> ComparisonPreview:
    planned = _planned_units(request.samples)
    rows: dict[Role, dict[SampleKey, MetricUnit]] = {
        role: {_sample_key(row): row.unit for row in table.rows}
        for role, table in tables.items()
    }
    base, candidate = rows["baseline"], rows["candidate"]
    coverage = compare(
        request.plan,
        _actual_coverage(split, request.baseline, tables["baseline"]),
        _actual_coverage(split, request.candidate, tables["candidate"]),
    )
    matched = {
        key for key, unit in planned.items() if base.get(key) == candidate.get(key) == unit
    }
    bad_unit = next(
        (
            role
            for role in _ROLES
            if any(unit != planned[key] for key, unit in rows[role].items() if key in planned)
        ),
        None,
    )
    context_changes = tuple(role for role in _ROLES if getattr(coverage, role).changed)
    issue_role: Role | None = None
    if context_changes:
        code = "context_mismatch"
        issue_role = context_changes[0] if len(context_changes) == 1 else None
        affected = f"the {issue_role} export" if issue_role else "both exports"
        step = f"Choose approved replacements for {affected} using the dataset and evaluator in the frozen plan."
    elif coverage.status == "blocked":
        code = "coverage_mismatch"
        step = "Choose approved exports that both cover every window in the frozen plan."
    elif bad_unit is not None:
        code = "sample_unit_mismatch"
        issue_role = bad_unit
        step = f"Have the {bad_unit} mapping approved for the unit in the frozen plan."
    elif base.keys() != planned.keys() or candidate.keys() != planned.keys():
        code = "sample_mismatch"
        step = "Choose approved exports with exactly the samples in the frozen plan."
    else:
        code = "ready_to_review"
        step = "Review both roles and their mapping changes before saving."

    baseline_preview, candidate_preview = previews["baseline"], previews["candidate"]
    return ComparisonPreview(
        choices=request,
        status="matched" if code == "ready_to_review" else "blocked",
        code=code,
        next_step=step,
        baseline=baseline_preview,
        candidate=candidate_preview,
        coverage=coverage,
        role=issue_role,
        field="unit" if code == "sample_unit_mismatch" else None,
        mapping_changes=tuple(
            field
            for field in _MAPPING_FIELDS
            if getattr(baseline_preview.profile, field)
            != getattr(candidate_preview.profile, field)
        ),
        matched_samples=len(matched),
        missing_samples=len(planned.keys() - (base.keys() & candidate.keys())),
        excluded_samples=len((base.keys() | candidate.keys()) - matched),
    )
