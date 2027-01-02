"""Rebuild a cited series in a temporary directory without modifying a report."""

import platform
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field

from .citations import Claim, ClaimManifest, _Record, check_claims
from .comparisons.context import ReviewConnection
from .decision_record import SharedDecision
from .pairing import Digest, Identifier
from .summary import _RECEIPT_LIMIT, _read


class FigurePlan(_Record):
    version: Literal["figure-plan-v1"] = "figure-plan-v1"
    decision_ref: Digest
    receipt_sha256: Digest
    manifest: ClaimManifest
    python_version: Identifier
    plotter_sha256: Digest
    artifact_sha256: Digest

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class Series(_Record):
    x_axis: Identifier
    y_axis: Identifier
    unit: Identifier
    transform: Identifier
    points: tuple[Claim, ...]


class Difference(_Record):
    target: str
    field: str
    expected: str
    actual: str


class FigureReview(_Record):
    plan: FigurePlan | None = None
    truncated: bool = False
    status: Literal["verified", "blocked"] = "blocked"
    code: str
    differences: tuple[Difference, ...] = ()
    series: Series | None = None
    artifact_sha256: Digest | None = None
    svg: bytes | None = Field(default=None, exclude=True, repr=False)


def _check_source(
    plan: FigurePlan, root: Path, connection: ReviewConnection, decision: SharedDecision
) -> FigureReview | None:
    if decision.reference != plan.decision_ref:
        return FigureReview(code="decision_unavailable")
    note = decision.read(connection)
    if note["status"] != "ready":
        return FigureReview(code="decision_unavailable")
    if note["scorecard_receipt"] != plan.receipt_sha256:
        return FigureReview(code="receipt_mismatch")
    check = check_claims(
        plan.manifest,
        root,
        approved_project=note["project"],
        receipt_sha256=plan.receipt_sha256,
    )
    if decision.read(connection) != note:
        return FigureReview(code="decision_unavailable")
    if check.status == "verified":
        return None
    claims = {point.target: point for point in plan.manifest.claims}
    return FigureReview(
        code=check.code,
        plan=plan,
        truncated=check.truncated,
        differences=tuple(
            Difference(
                target=m.target,
                field=m.field,
                expected=str(m.expected),
                actual=str(getattr(claims[m.target], m.field)),
            )
            for m in check.mismatches
        ),
    )


def _plot(script: bytes, series: Series) -> tuple[Series, bytes, str]:
    with TemporaryDirectory() as folder:
        cwd = Path(folder)
        (cwd / "plot.py").write_bytes(script)
        subprocess.run(
            [sys.executable, "-I", "-S", "plot.py"],
            cwd=cwd,
            env={},
            input=series.model_dump_json().encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=10,
        )
        raw, _ = _read(cwd, "series.json", _RECEIPT_LIMIT)
        svg, snapshot = _read(cwd, "figure.svg", _RECEIPT_LIMIT)
        return Series.model_validate_json(raw), svg, snapshot.sha256


def _differences(expected: Series, actual: Series, approved: str, digest: str):
    for field in ("x_axis", "y_axis", "unit", "transform"):
        before, after = getattr(expected, field), getattr(actual, field)
        if before != after:
            yield Difference(target="figure", field=field, expected=before, actual=after)
    if len(expected.points) != len(actual.points):
        yield Difference(
            target="figure",
            field="point_count",
            expected=str(len(expected.points)),
            actual=str(len(actual.points)),
        )
    for point, plotted in zip(expected.points, actual.points, strict=False):
        for field, before in point:
            after = getattr(plotted, field)
            if before != after:
                yield Difference(
                    target=point.target, field=field, expected=str(before), actual=str(after)
                )
    if digest != approved:
        yield Difference(
            target="figure", field="artifact_sha256", expected=approved, actual=digest
        )


def rebuild_figure(
    plan: FigurePlan,
    *,
    approved_sha256: str,
    root: Path,
    connection: ReviewConnection,
    decision: SharedDecision,
    plotter: Path,
) -> FigureReview:
    """Run trusted host scripts only. Temporary output offers no sandbox."""
    try:
        plan = FigurePlan.model_validate(plan)
    except ValueError:
        return FigureReview(code="invalid_plan")
    if plan.fingerprint != approved_sha256:
        return FigureReview(code="plan_changed")
    if blocked := _check_source(plan, root, connection, decision):
        return blocked
    if plan.python_version != platform.python_version():
        return FigureReview(code="version_changed")
    points = plan.manifest.claims
    expected = Series(
        x_axis="window",
        y_axis=points[0].metric,
        unit=points[0].unit,
        transform="half-even",
        points=points,
    )
    try:
        script, snapshot = _read(plotter.parent, plotter.name, _RECEIPT_LIMIT)
        if snapshot.sha256 != plan.plotter_sha256:
            return FigureReview(code="plotter_changed")
        actual, svg, digest = _plot(script, expected)
    except (ValueError, OSError, subprocess.SubprocessError):
        return FigureReview(code="plot_failed")
    if blocked := _check_source(plan, root, connection, decision):
        return blocked
    differences = tuple(_differences(expected, actual, plan.artifact_sha256, digest))
    if differences:
        return FigureReview(
            code="figure_mismatch", plan=plan, differences=differences, artifact_sha256=digest
        )
    return FigureReview(
        status="verified",
        code="figure_verified",
        plan=plan,
        series=actual,
        artifact_sha256=digest,
        svg=svg,
    )
