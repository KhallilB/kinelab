"""Read display-safe questions from one host-selected, trusted launch file."""

import json
from hashlib import sha256
from pathlib import Path

from .comparisons.context import (
    MAX_ADVICE,
    MeasurementReview,
    _Evidence,
    _load,
    _Question,
)
from .comparisons.context import ReviewConnection as _PinnedConnection
from .comparisons.coverage import COVERAGE_LIMITATION, run_summaries
from .decision_view import decision_view

__all__ = ["MAX_ADVICE", "MeasurementReview", "ReviewConnection"]


class ReviewConnection(_PinnedConnection):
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
