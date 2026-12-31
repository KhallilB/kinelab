"""Inspect synthetic measurement changes from two temporary receipts."""

import argparse
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from kinelab.admission import Admission, Policy, Source
from kinelab.compare_preview import (
    ComparisonRequest,
    ExportChoice,
    PlannedSample,
    preview_comparison,
)
from kinelab.decision_view import Measure, decision_page, decision_view, observation_bytes
from kinelab.observations import Measurement, ObservationPlan, ObservationRun, PlannedMetric
from kinelab.receipt import Artifact, parse_receipt, resolve_receipt
from kinelab.summary import comparison_evidence
from kinelab.workspace import Workspace

ROOT = Path(__file__).resolve().parent / "verified-run"
PROFILE = b"""schema = "mapping-v1"
source_unit = "s"
target_unit = "s"
conversion = "identity"
timebase = {numerator = 1, denominator = 1}

[columns]
interval_id = "clip"
metric_id = "measure"
tick = "frame"
value = "duration"
unit = "units"
"""


def export_bytes(rows):
    return (
        "clip,measure,frame,duration,units\n"
        + "".join(f"{r.window_id},{r.metric_id},0,{r.value},s\n" for r in rows)
    ).encode()


def sample(*, missing=False, project="movement", label="Delay"):
    with TemporaryDirectory() as folder:
        root = copytree(ROOT, Path(folder) / "sample")
        return _sample(root, missing, project, label)


def _sample(root, missing, project, label):
    original, revised = (
        parse_receipt((root / name).read_bytes()) for name in ("receipt.json", "candidate.json")
    )
    coverage, _ = resolve_receipt(original, root, approved_project="movement")
    windows = sorted(coverage.windows)
    names = ("delay", "arrival", "departure")
    context = {"project": project, "plan_sha256": original.plan.sha256, "coverage": coverage}
    plan = ObservationPlan(
        **context,
        metrics=tuple(
            PlannedMetric(
                metric_id=name,
                unit="s",
                definition_sha256="a" * 64,
                baseline_run_id=original.run_id,
            )
            for name in names
        ),
    )
    contents = {"profile": PROFILE}

    def pair(receipt, values):
        rows = tuple(
            Measurement(
                metric_id=name,
                unit="s",
                definition_sha256="a" * 64,
                window_id=window,
                value=value,
            )
            for window in windows
            for name, value in zip(names, values, strict=True)
            if value is not None
        )
        run = ObservationRun(**context, run_id=receipt.run_id, rows=rows)
        export = export_bytes(rows)
        contents[run.run_id] = export

        def save(name, data):
            path = f"{run.run_id}-{name}"
            (root / path).write_bytes(data)
            return Artifact(id=name, path=path, size=len(data), sha256=sha256(data).hexdigest())

        outputs = tuple(
            save(name, data)
            for name, data in (("export", export), ("observations", observation_bytes(run)))
        )
        choice = ExportChoice(
            source_id=run.run_id,
            mapping_id="profile",
            source_sha256=outputs[0].sha256,
            dataset_sha256=coverage.dataset_sha256,
            evaluator_sha256=coverage.evaluator_sha256,
        )
        return run, choice, receipt.model_copy(update={"project": project, "outputs": outputs})

    baseline, before, left = pair(original, (120, 180, 60))
    candidate, after, right = pair(revised, (0, None if missing else 120, 60))
    request = ComparisonRequest(
        project=project,
        plan=coverage,
        plan_id="timing",
        baseline=before,
        candidate=after,
        samples=tuple(
            PlannedSample(interval_id=window, metric_id=name, unit="s", seconds=Fraction(0))
            for window in windows
            for name in names
        ),
    )
    participants = frozenset({"demo"})
    policy = Policy(
        "demo",
        participants,
        tuple(
            Source(
                name, sha256(data).hexdigest(), frozenset({"preview"}), participants, "demo", ()
            )
            for name, data in contents.items()
        ),
    )
    preview = preview_comparison(
        request,
        approved_project=project,
        approved_plan=request,
        gate=Admission(lambda: policy, lambda name: sha256(contents[name]).hexdigest()),
        read=contents.__getitem__,
    )
    workspace = Workspace(
        schema="workspace-v1",
        project=project,
        capabilities=["comparison"],
        reviews=[
            {
                "id": name,
                "label": label if name == "delay" else name.title(),
                "capability": "comparison",
            }
            for name in names
        ],
    )
    registry = (
        (root / "projects.toml")
        .read_text()
        .replace("[projects.movement]", f"[projects.{project}]")
    )
    (root / "registry.toml").write_text(registry)
    catalog = root / "comparisons.toml"
    lines = [
        'schema = "comparison-catalog-v1"',
        "[comparisons.stop]",
        f'project = "{project}"',
        'registry = "registry.toml"',
    ]
    for role, receipt in (("baseline", left), ("candidate", right)):
        data = receipt.model_dump_json().encode()
        (root / f"{role}.json").write_bytes(data)
        lines.extend(
            [
                f"[comparisons.stop.{role}]",
                f'receipt = "{role}.json"',
                f'sha256 = "{sha256(data).hexdigest()}"',
            ]
        )
    catalog.write_text("\n".join(lines))
    return {
        "plan": plan,
        "baseline": baseline,
        "candidate": candidate,
        "preview": preview,
        "evidence": comparison_evidence(catalog, "stop"),
        "workspace": workspace,
        "measures": tuple(
            Measure(
                metric_id=name,
                review_id=name,
                preferred="higher" if name == "arrival" else "lower",
                minutes=True,
            )
            for name in names
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "case", choices=("complete", "missing", "unverified"), default="complete", nargs="?"
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--html", action="store_true")
    args = parser.parse_args()
    inputs = sample(missing=args.case == "missing")
    if args.case == "unverified":
        inputs["evidence"] = None
    result = decision_view(**inputs)
    print(
        result.model_dump_json()
        if args.json
        else decision_page(result)
        if args.html
        else result.text()
    )
