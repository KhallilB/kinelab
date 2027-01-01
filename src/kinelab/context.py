"""Read display-safe questions from one host-selected, trusted launch file."""

import json
import tomllib
from copy import deepcopy
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from .decision_view import DecisionRow, decision_view
from .pairing import Identifier
from .projects import Selection, resolve_project
from .review_brief import Resume
from .review_support import SourceSupport
from .summary import _bounded_snapshot, _read, pin_comparison_evidence
from .tracking import COVERAGE_LIMITATION, run_summaries
from .workspace import Key, Review, Workspace
from .workspace_context import ReviewGrants, workspace_context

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

    def _questions(self) -> dict[str, tuple[_Question, _Evidence | None]] | None:
        initial = self._initial
        if initial is None:
            return None
        current = _load(self._path, self._resume)
        if (
            current is None
            or initial.registry != current.registry
            or initial.binding != current.binding
            or initial.selection != current.selection
            or not self._can_resume(current)
        ):
            self._initial = None
            return None
        result = {}
        for key, question in initial.reviews.items():
            if key in self._revoked:
                continue
            now = current.reviews.get(key)
            pinned = self._pinned[key]
            if (
                now is None
                or now.label != question.label
                or now.capability != question.capability
                or (pinned is not None and pinned not in now.evidence)
            ):
                self._revoked.add(key)
                continue
            result[key] = question, pinned
        return result

    def get_review(self) -> dict:
        initial = self._initial
        questions = self._questions()
        if not initial or not questions or initial.selection not in questions:
            return self._resume.refusal() if self._resume else {"status": "unavailable"}
        question, evidence = questions[initial.selection]
        if evidence is None:
            return {"status": "unavailable"}
        review = {
            "schema": "review-v1",
            "status": "ready",
            "project": initial.binding.project,
            "turn_ref": self._turn,
            "selection": question.id,
            "question": question.label,
            "evidence_revision": evidence.revision,
            "sample": evidence.sample,
            "unit": evidence.unit,
            "completeness": evidence.completeness,
            "measurements": list(evidence.measurements),
            "checks": list(evidence.checks),
        }

        if self._resume:
            request = self._resume.request
            review["question"] = request.question
            review["checks"] = [request.check_id]
            review["measurements"] = [request.check_id]
            review["brief"] = request.preview(
                review, initial.binding.policy_version, self._resume_row
            )
        return review

    def same_turn(self, turn_ref: str) -> bool:
        """Check the turn without invoking host callbacks after a final grant read."""
        initial = self._initial
        return (
            self._turn == turn_ref
            and initial is not None
            and initial.selection not in self._revoked
        )

    def approves_recording(self, interval_id: str, recording_id: str) -> bool:
        binding = self._measurements
        if not binding or not binding.support or binding.window_id != interval_id:
            return False
        inputs = binding.inputs
        support = binding.support
        return (
            dict(support.grouping.approved).get(interval_id) == recording_id
            and support.count(inputs["plan"], inputs["baseline"], inputs["candidate"])
            is not None
        )

    def support_id(self) -> str | None:
        binding = self._measurements
        if binding and binding.support and not self._resume:
            check_id = binding.support.grouping.check_id
            if check_id != "coverage" and check_id in self.inspection_ids():
                return check_id
        return None

    def inspect_support(self, *, turn_ref: str, check_id: str) -> dict:
        unknown = {
            "status": "unavailable",
            "code": "support_unknown",
            "next_step": "Reopen the review and verify the approved recording groups for both runs.",
        }
        binding = self._measurements
        if (
            turn_ref != self._turn
            or not binding
            or not binding.support
            or not check_id
            or check_id != self.support_id()
            or not self.can_inspect()
        ):
            return unknown
        inputs = binding.inputs
        count = binding.support.count(inputs["plan"], inputs["baseline"], inputs["candidate"])
        if count is None:
            return unknown
        check = self.inspect_check(turn_ref=turn_ref, check_id=check_id)
        if (
            check.get("schema") != "review-measurement-v1"
            or check["status"] != "ready"
            or not binding.support.allowed()
        ):
            return unknown
        return {
            "schema": "review-support-v1",
            "status": "ready",
            "turn_ref": turn_ref,
            "check_id": check_id,
            "evidence_revision": check["evidence_revision"],
            "paired_windows": len(inputs["plan"].coverage.windows),
            "independent_recordings": count,
            "limitation": "Repeat trials count once per approved recording. This count cannot establish significance or cause.",
            "next_step": "Check the recording assignments against the original trials.",
        }

    def can_inspect(self) -> bool:
        return self._coverage is not None and self.get_review()["status"] == "ready"

    def inspect_check(self, *, turn_ref: str, check_id: str) -> dict:
        unavailable = {
            "status": "unavailable",
            "code": "check_unavailable",
            "next_step": "Check your access and reopen the approved review.",
        }
        if (
            turn_ref != self._turn
            or check_id not in self.inspection_ids()
            or not self.can_inspect()
        ):
            return unavailable
        evidence = self._coverage()
        summary = evidence.summary
        result = summary.model_dump(mode="json", exclude_none=True)
        review = self.get_review()
        if review["status"] != "ready":
            return unavailable
        if summary.coverage is None:
            return result
        source = {
            "turn_ref": self._turn,
            "check_id": check_id,
            "sample": review["sample"],
            "unit": review["unit"],
            "evidence_revision": review["evidence_revision"],
        }
        if check_id == "coverage":
            coverage_binding = self._pinned[review["selection"]].coverage
            answer = {
                "schema": "review-check-v1",
                "status": "ready",
                **source,
                "limitation": COVERAGE_LIMITATION,
                "summary": result,
            }
            if coverage_binding.include_runs:
                answer["runs"] = run_summaries(evidence)
            return answer

        binding = self._measurements
        if not binding or binding.inputs["evidence"] != evidence:
            return unavailable
        view = decision_view(**(binding.inputs | {"evidence": evidence}))
        row = next(
            (
                r
                for r in view.rows
                if r.metric_id == check_id and r.window_id == binding.window_id
            ),
            None,
        )
        if not row or not self.can_inspect():
            return unavailable
        code, next_step = view.code, view.next_step
        if (self._resume or binding.support) and view.status == "review":
            if row.change == "unchanged":
                code, next_step = "unchanged", "Review the planned intervals."
            else:
                code = "changed"
                next_step = f"Inspect interval {row.window_id} before drawing conclusions."
        return {
            "schema": "review-measurement-v1",
            "status": "ready" if view.status == "review" else "blocked",
            **source,
            "scored_offset_seconds": str(binding.offset_seconds),
            "row": row.model_dump(exclude={"label"}),
            "code": code,
            "next_step": next_step,
            "limitation": view.limitations,
        }

    def prepare_reply(self, *, turn_ref: str, check_id: str, advice: str) -> dict:
        if (
            not isinstance(advice, str)
            or len(advice) > MAX_ADVICE
            or not advice.strip()
            or not advice.isprintable()
        ):
            return {"status": "invalid_request"}
        facts = self.inspect_check(turn_ref=turn_ref, check_id=check_id)
        if facts.get("schema") not in {"review-check-v1", "review-measurement-v1"}:
            return facts
        check = facts.get("summary", facts)
        if check["status"] == "blocked":
            next_step = check["next_step"]
        else:
            source = f"{facts['unit']} {facts['sample']}"
            next_step = f"Compare the original recording at {source} with both exports."
        return {
            "schema": "review-reply-v1",
            "status": facts["status"],
            "turn_ref": facts["turn_ref"],
            "check_id": facts["check_id"],
            "facts": facts,
            "untrusted_advice": advice,
            "cause": "unknown",
            "limitation": "This check cannot establish what caused the change.",
            "next_step": next_step,
        }

    def overview(self, *, status: str | None = None, offset: int = 0, limit: int = 10) -> dict:
        if (
            status not in (None, "ready", "blocked")
            or type(offset) is not int
            or not 0 <= offset <= 256
            or type(limit) is not int
            or not 1 <= limit <= 20
        ):
            return {"status": "invalid_request"}
        initial = self._initial
        questions = self._questions()
        if not initial or questions is None:
            return self._resume.refusal() if self._resume else {"status": "unavailable"}
        visible = {}
        # Offsets count the original filtered list even when earlier grants disappear.
        position = 0
        for key, evidence in self._pinned.items():
            blockers = []
            if evidence is None:
                blockers.append("missing_evidence")
            elif evidence.completeness == "incomplete":
                blockers.append("incomplete_export")
            state = "blocked" if blockers else "ready"
            if status is not None and status != state:
                continue
            position += 1
            if key not in questions:
                continue
            question = initial.reviews[key]
            readable = key == initial.selection and evidence is not None
            visible[position - 1] = {
                "id": question.id,
                "label": self._resume.request.question if self._resume else question.label,
                "capability": question.capability,
                "status": state,
                "blockers": blockers,
                "actions": ["get_review"] if readable else [],
            }
        identity = json.dumps([initial.binding.project, status, list(visible.values())])
        remaining = [index for index in visible if index >= offset]
        next_offset = remaining[limit] if len(remaining) > limit else None
        return {
            "schema": "overview-v1",
            "status": "ready",
            "project": initial.binding.project,
            "reviews": [visible[i] for i in remaining[:limit]],
            "next_offset": next_offset,
            "list_id": sha256(identity.encode()).hexdigest(),
        }


def _screen(page):
    from html import escape

    from .review_page import _page

    if page["status"] == "list_changed":
        return _page("Review list changed", "Restart without --offset and --list-id.")
    if page["status"] != "ready":
        return _page("Review list unavailable", "Check your access and reconnect.")
    rows = []
    for q in page["reviews"]:
        codes = " · ".join([q["id"], *q["blockers"], *q["actions"]])
        state = "Ready"
        if q["blockers"]:
            state = (
                "Incomplete export"
                if "incomplete_export" in q["blockers"]
                else "No evidence yet"
            )
        guidance = "Ask about this question." if q["actions"] else "No check is available here."
        rows.append(
            f"<details><summary>{escape(q['label'])} · {state}</summary>"
            f"<p>{guidance} <code>{escape(codes)}</code></p></details>"
        )
    body = "".join(rows) or "<p>No matching questions.</p>"
    if page["next_offset"] is not None:
        body += (
            f"<p>For more, run again with <code>--offset {page['next_offset']} "
            f"--list-id {page['list_id']}</code>.</p>"
        )
    return _page(
        "Review questions",
        f"Project {page['project']}. No evidence opened.",
        f'<div class="questions">{body}</div>',
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("launch", type=Path)
    parser.add_argument("--html", action="store_true")
    parser.add_argument("--status", choices=["ready", "blocked"])
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--list-id")
    args = vars(parser.parse_args())
    list_id = args.pop("list_id")
    screen = args.pop("html")
    data = ReviewConnection(args.pop("launch")).overview(**args)
    paging = args["offset"] or list_id is not None
    if data["status"] == "ready" and paging and list_id != data["list_id"]:
        data = {"status": "list_changed"}
    print(_screen(data) if screen else json.dumps(data))
    raise SystemExit(0 if data["status"] == "ready" else 2)
