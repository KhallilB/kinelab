"""Describe paired observations from one host-approved comparison."""

import json
from fractions import Fraction
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, Field, FiniteFloat

from .compare_preview import ComparisonPreview, ExportChoice, ExportPreview, measurement_digest
from .observations import ObservationPlan, ObservationRun, compare_observations
from .pairing import Identifier
from .receipt import _RunReceipt
from .summary import ComparisonEvidence
from .workspace import Key, Workspace


class Measure(BaseModel, frozen=True, extra="forbid", strict=True):
    metric_id: Identifier
    review_id: Key
    preferred: Literal["lower", "higher"]
    minutes: bool = False


class DecisionRow(BaseModel, frozen=True):
    metric_id: str
    label: str
    preferred: Literal["lower", "higher"]
    window_id: str
    unit: str
    baseline: FiniteFloat | None
    candidate: FiniteFloat | None
    delta: FiniteFloat | None
    change: Literal["missing", "unverified", "improved", "worsened", "unchanged"]

    def display(self, value: float | None) -> str:
        if value is None:
            return (
                f"missing ({self.unit})"
                if self.baseline is self.candidate is None
                else "missing"
            )
        return f"{str(value).removesuffix('.0')} {self.unit}"

    def difference(self) -> str:
        sign = "+" if self.delta is not None and self.delta > 0 else ""
        return "unverified" if self.change == "unverified" else sign + self.display(self.delta)


class DecisionView(BaseModel, frozen=True, serialize_by_alias=True):
    version: Literal["decision-view-v1"] = Field("decision-view-v1", alias="schema")
    status: Literal["review", "blocked"]
    code: str
    decision: str
    next_step: str
    project: str
    split: str
    windows: int
    evidence: Literal["paired", "incomplete"]
    limitations: str
    first_window: str | None = None
    rows: tuple[DecisionRow, ...] = ()

    def text(self) -> str:
        count = "interval" if self.windows == 1 else "intervals"
        lines = [
            self.decision,
            self.next_step,
            f"{self.project} · {self.split} · {self.windows} planned {count} · {self.code}",
            f"Evidence {self.evidence}. {self.limitations}",
        ]
        if self.rows:
            lines.append("Difference = candidate minus baseline")
        for row in self.rows:
            verdict = f" · {row.change}" if row.delta is not None else ""
            lines.append(
                f"{row.label} ({row.metric_id}) · {row.window_id} · {row.preferred} preferred · "
                f"baseline {row.display(row.baseline)} · candidate {row.display(row.candidate)} · "
                f"difference {row.difference()}{verdict}"
            )
        if self.first_window:
            lines.append(f"First interval to inspect · {self.first_window}")
        return "\n".join(lines)


def observation_bytes(run: ObservationRun) -> bytes:
    """Pin the output independently of the iteration order of coverage windows."""
    data = run.model_dump(mode="json", by_alias=True)
    data["coverage"]["windows"] = sorted(run.coverage.windows)
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def decision_view(
    plan: ObservationPlan,
    baseline: ObservationRun,
    candidate: ObservationRun,
    *,
    preview: ComparisonPreview,
    evidence: ComparisonEvidence | None,
    workspace: Workspace,
    measures: tuple[Measure, ...],
) -> DecisionView:
    """Use the host-verified receipt pair and summary for the same approved catalog entry."""
    scope = {
        "project": plan.project,
        "split": plan.coverage.split,
        "windows": len(plan.coverage.windows),
    }

    def blocked(code, step, rows=(), first_window=None):
        return DecisionView(
            **scope,
            status="blocked",
            code=code,
            decision="The comparison is incomplete.",
            next_step=step,
            evidence="incomplete",
            limitations="No direction can be inferred for the full plan.",
            rows=rows,
            first_window=first_window,
        )

    summary = evidence.summary if evidence else None
    receipts = evidence.receipts if evidence else None
    request = preview.choices
    if workspace.project != plan.project or request.project != plan.project:
        return blocked("project_mismatch", "Reopen the review in the approved project.")
    if summary is not None and summary.status != "matched":
        return blocked(summary.code, summary.next_step)
    if preview.status != "matched" and not (
        preview.status == "blocked" and preview.code == "sample_mismatch"
    ):
        return blocked(preview.code, preview.next_step)
    windows = tuple(dict.fromkeys(s.interval_id for s in request.samples))
    expected = {(w, m.metric_id, m.unit) for w in windows for m in plan.metrics}
    actual = {(s.interval_id, s.metric_id, s.unit) for s in request.samples}
    if (
        request.plan != plan.coverage
        or actual != expected
        or len(actual) != len(request.samples)
    ):
        return blocked("plan_mismatch", "Restore the planned intervals, measures and units.")
    labels = {r.id: r.label for r in workspace.reviews}
    preferences = {m.metric_id: m for m in measures}
    if (
        len(measures) != len(plan.metrics)
        or set(preferences) != {m.metric_id for m in plan.metrics}
        or any(m.review_id not in labels for m in measures)
        or any(preferences[m.metric_id].minutes and m.unit != "s" for m in plan.metrics)
    ):
        return blocked(
            "measure_mismatch", "Check the planned measures, display units and review labels."
        )

    pairs = compare_observations(plan, (baseline,), candidate)
    if pairs.status == "blocked" and pairs.code != "missing_measurement":
        return blocked(pairs.code, "Restore the approved runs and their planned measurements.")
    if summary is None or receipts is None or len(receipts) != 2:
        return blocked(
            "missing_execution", "Verify both execution receipts before comparing measurements."
        )
    if (
        evidence.plan != plan.coverage
        or summary.coverage is None
        or summary.coverage.status != "matched"
        or summary.coverage != preview.coverage
        or summary.coverage.expected != len(windows)
        or not _matches(receipts[0], baseline, request.baseline, preview.baseline)
        or not _matches(receipts[1], candidate, request.candidate, preview.candidate)
    ):
        return blocked(
            "execution_mismatch",
            "Verify the original outputs and receipts for both selected runs.",
        )

    if preview.status != "matched" and pairs.status == "matched":
        return blocked(preview.code, preview.next_step)
    before = {(r.window_id, r.metric_id): r.value for r in baseline.rows}
    after = {(r.window_id, r.metric_id): r.value for r in candidate.rows}
    deltas = (
        {(p.window_id, p.metric_id): p.delta for p in pairs.deltas}
        if pairs.status == "matched"
        else {}
    )
    rows = []
    for w in windows:
        for metric in plan.metrics:
            measure = preferences[metric.metric_id]
            key = w, metric.metric_id
            left, right = before.get(key), after.get(key)
            delta = deltas.get(key)
            if left is None or right is None:
                change = "missing"
            elif left == right:
                change = "unchanged"
                delta = 0
            elif delta is None:
                change = "unverified"
            else:
                change = (
                    "improved" if (delta > 0) == (measure.preferred == "higher") else "worsened"
                )
            scale = 60 if measure.minutes else 1
            rows.append(
                DecisionRow(
                    metric_id=metric.metric_id,
                    label=labels[measure.review_id],
                    window_id=w,
                    unit="min" if measure.minutes else metric.unit,
                    preferred=measure.preferred,
                    baseline=None if left is None else left / scale,
                    candidate=None if right is None else right / scale,
                    delta=None if delta is None else delta / scale,
                    change=change,
                )
            )
    if pairs.status == "blocked":
        missing = next(r.window_id for r in rows if r.change == "missing")
        return blocked(
            pairs.code,
            "Restore the missing measurements for both runs and retry.",
            tuple(rows),
            missing,
        )
    first = next((r.window_id for r in rows if r.change != "unchanged"), None)
    return DecisionView(
        **scope,
        status="review",
        code="changed" if first else "unchanged",
        decision="The paired measurements changed."
        if first
        else "All paired measurements are unchanged.",
        next_step=f"Inspect interval {first} before drawing conclusions."
        if first
        else "Review the planned intervals.",
        evidence="paired",
        limitations="These observations alone cannot establish significance or overall quality.",
        rows=tuple(rows),
        first_window=first,
    )


def _matches(
    receipt: _RunReceipt,
    run: ObservationRun,
    choice: ExportChoice,
    export: ExportPreview | None,
) -> bool:
    outputs = {a.sha256 for a in receipt.outputs}
    return (
        export is not None
        and export.choice == choice
        and export.values_sha256
        == measurement_digest(
            (r.window_id, r.metric_id, r.unit, Fraction(str(r.value))) for r in run.rows
        )
        and receipt.project == run.project
        and receipt.run_id == run.run_id
        and receipt.plan.sha256 == run.plan_sha256
        and receipt.dataset.sha256 == run.coverage.dataset_sha256
        and receipt.evaluator.sha256 == run.coverage.evaluator_sha256
        and choice.source_sha256 in outputs
        and sha256(observation_bytes(run)).hexdigest() in outputs
    )


def decision_page(view: DecisionView) -> str:
    from html import escape

    from .review_page import _page

    body = f"<p>{escape(view.limitations)}</p>"
    if view.rows:
        rows = []
        for row in view.rows:
            after = escape(row.display(row.candidate))
            before = escape(row.display(row.baseline))
            delta = escape(row.difference())
            change = "" if row.delta is None else f"<small>{row.change}</small>"
            rows.append(f"""<tr>
              <th scope="row">{escape(row.label)}
                <small>{escape(row.metric_id)} · {escape(row.window_id)}</small></th>
              <td><span aria-hidden="true">Baseline</span>{before}</td>
              <td><span aria-hidden="true">Candidate</span>{after}</td>
              <td data-change="{row.change}"><span aria-hidden="true">Difference</span>{delta}{change}</td>
            </tr>""")
        first = view.first_window or view.rows[0].window_id
        guide = "".join(
            f"<li>{escape(row.label)} · {row.preferred} is better</li>"
            for row in view.rows
            if row.window_id == first
        )
        body = f"""<div class="comparison">
          <table class="kb-table">
            <caption>Difference = candidate minus baseline</caption>
            <thead><tr>
              <th scope="col">Measure</th><th scope="col">Baseline</th>
              <th scope="col">Candidate</th><th scope="col">Difference</th>
            </tr></thead>
            <tbody>{"".join(rows)}</tbody>
          </table>
          <details>
            <summary>Check interval {escape(first)}</summary>
            <ul>{guide}</ul>
          </details>
        </div>{body}"""
    return _page(
        view.decision,
        view.next_step,
        body + f"<p>Evidence {view.evidence} · {view.windows} planned "
        f"{'interval' if view.windows == 1 else 'intervals'} · {escape(view.code)}</p>",
        title="Compare measurements",
        context=f"{view.project} · {view.split}",
    )
