"""Read display-safe questions from one host-selected, trusted launch file."""

import json
from hashlib import sha256
from pathlib import Path

from .comparisons.context import (
    MAX_ADVICE,
    MeasurementReview,
)
from .comparisons.context import ReviewConnection as _PinnedConnection
from .comparisons.coverage import COVERAGE_LIMITATION, run_summaries
from .decision_view import decision_view

__all__ = ["MAX_ADVICE", "MeasurementReview", "ReviewConnection"]


class ReviewConnection(_PinnedConnection):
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
