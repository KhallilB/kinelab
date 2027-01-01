"""Compare two saved predictors on one approved scalar playback collection."""

from collections.abc import Callable
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from statistics import mean
from typing import Literal, Self

from pydantic import Field, FiniteFloat, TypeAdapter, model_validator

from .authority import AuthorityPolicy, AuthorityResult, Trace, check_authority
from .observations import PlannedMetric
from .pairing import Digest, Identifier
from .preview import _call_provider, _fingerprint, _require_approval
from .publication import _publish
from .regression import MetricRule, _evaluate
from .training_run import Checkpoint, CheckpointRef, _Record, inspect_checkpoint

type Signal = tuple[FiniteFloat, ...]
_SIGNAL = TypeAdapter(Signal, config={"hide_input_in_errors": True})
type Split = Literal["development", "validation"]


class Playback(_Record):
    recording: bytes
    perturbations: tuple[Signal, ...] = Field(min_length=1)

    @property
    def recording_sha256(self) -> str:
        return sha256(self.recording).hexdigest()

    @property
    def truth(self) -> Signal:
        return _SIGNAL.validate_python(self.recording.split())

    @property
    def digest(self) -> str:
        return _fingerprint((self.truth, self.perturbations))


class Source(_Record):
    source: Identifier
    group: Identifier
    split: Split
    recording_sha256: Digest
    digest: Digest


class ReviewPlan(_Record):
    kept: CheckpointRef
    candidate: CheckpointRef
    sources: tuple[Source, ...]
    authority: AuthorityPolicy
    control: Literal["mean"] | None
    tolerance: FiniteFloat = Field(ge=0)
    minimum_support: int = Field(ge=2)

    @model_validator(mode="after")
    def independent(self) -> Self:
        if {s.split for s in self.sources} != {"development", "validation"}:
            raise ValueError("both_cohorts_required")
        for key in ("source", "group", "recording_sha256", "digest"):
            if len({getattr(s, key) for s in self.sources}) != len(self.sources):
                raise ValueError("repeated_source")
        return self

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.model_dump())


class Peak(_Record):
    frame: int
    kept: FiniteFloat
    candidate: FiniteFloat


class Comparison(_Record):
    source: Identifier
    trial: int
    kept: FiniteFloat
    candidate: FiniteFloat
    control: FiniteFloat | None
    kept_peak: Peak
    candidate_peak: Peak
    authority: AuthorityResult
    failures: tuple[str, ...]


class Cohort(_Record):
    split: Split
    sources: int
    comparisons: int
    effect: FiniteFloat | None
    status: str
    missing: tuple[str, ...]
    rows: tuple[Comparison, ...]


class Report(_Record):
    version: Literal["model-review-v1"] = "model-review-v1"
    plan: Digest
    kept: Digest
    candidate: Digest
    kept_history: int
    candidate_history: int
    kept_lookahead: int
    candidate_lookahead: int
    control: Literal["mean"] | None
    omitted_start: int
    omitted_end: int
    cohorts: tuple[Cohort, ...]
    recommendation: Literal["withheld", "human_review"]

    def text(self) -> str:
        lines = [
            self.recommendation,
            f"kept {self.kept} candidate {self.candidate}",
            (
                f"history {self.kept_history}/{self.candidate_history} "
                f"lookahead {self.kept_lookahead}/{self.candidate_lookahead} control {self.control}"
            ),
            f"Omitted {self.omitted_start} start and {self.omitted_end} end frames",
        ]
        for cohort in self.cohorts:
            lines.append(
                f"{cohort.split} {cohort.sources} sources, {cohort.comparisons} comparisons, "
                f"effect {cohort.effect} {cohort.status} {' '.join(cohort.missing)}".rstrip()
            )
            for row in cohort.rows:
                label = f"perturbation {row.trial}" if row.trial else "untouched"
                lines.append(
                    f"{row.source} {label} kept {row.kept} candidate {row.candidate} "
                    f"control {row.control} events {row.authority.status} "
                    f"{row.authority.interval_id or ''} {' '.join(row.failures)}".rstrip()
                )
                for model, peak in (("kept", row.kept_peak), ("candidate", row.candidate_peak)):
                    lines.append(
                        f"{model} peak frame {peak.frame} kept {peak.kept} "
                        f"candidate {peak.candidate}"
                    )
        return "\n".join(lines)


type Predictor = Callable[[Checkpoint, Signal], float]
type Tracer = Callable[[str, int, Signal], Trace | None]


def _history(model: Checkpoint) -> int:
    return model.recipe.width - model.recipe.lookahead - 1


def _compare(
    plan: ReviewPlan,
    source: str,
    trial: int,
    signal: Signal,
    truth: Signal,
    frames: range,
    kept: Checkpoint,
    candidate: Checkpoint,
    predict: Predictor,
    trace: Tracer | None,
) -> Comparison:
    def windows(model: Checkpoint):
        return tuple(
            signal[i - _history(model) : i + model.recipe.lookahead + 1] for i in frames
        )

    def errors(values):
        return tuple(abs(value - truth[i]) for i, value in zip(frames, values, strict=True))

    old = errors(
        _call_provider("prediction_unavailable", predict, kept, w) for w in windows(kept)
    )
    contexts = windows(candidate)
    outputs = tuple(
        _call_provider("prediction_unavailable", predict, candidate, w) for w in contexts
    )
    new = errors(outputs)
    control = mean(errors(map(mean, contexts))) if plan.control else None
    old_mean, new_mean = mean(old), mean(new)
    failures = []
    if max(new) > max(old):
        failures.append("peak_loss")
    if not trial and new_mean > old_mean:
        failures.append("untouched_loss")
    if control is not None and new_mean > control + plan.tolerance:
        failures.append("control_loss")
    if control is None and (
        candidate.recipe.lookahead > kept.recipe.lookahead
        or _history(candidate) > _history(kept)
    ):
        failures.append("missing_control")
    observed = (
        _call_provider("trace_unavailable", trace, source, trial, outputs) if trace else None
    )
    authority = check_authority(plan.authority, observed)
    if authority.status not in ("verified", "inapplicable"):
        failures.append(authority.status)

    def peak(values):
        index = values.index(max(values))
        return Peak(frame=frames[index], kept=old[index], candidate=new[index])

    return Comparison(
        source=source,
        trial=trial,
        kept=old_mean,
        candidate=new_mean,
        control=control,
        authority=authority,
        kept_peak=peak(old),
        candidate_peak=peak(new),
        failures=tuple(failures),
    )


def _cohort(
    plan: ReviewPlan, split: Split, rows: list[Comparison], missing: list[str]
) -> Cohort:
    samples = {}
    for row in rows:
        if row.trial:
            samples.setdefault(row.source, []).append(
                Fraction(row.candidate) - Fraction(row.kept)
            )
    effect = None
    status = "missing_source"
    if not missing:
        metric = PlannedMetric(
            metric_id="absolute_error",
            unit="1",
            definition_sha256=_fingerprint("absolute_error_v1"),
            baseline_run_id="kept",
        )
        rule = MetricRule(
            metric_id=metric.metric_id,
            direction="lower",
            decision="mean_loss",
            minimum_support=plan.minimum_support,
            tolerance=plan.tolerance,
        )
        try:
            result = _evaluate(metric, rule, samples, 0)
            status, effect = result.status, result.effect
        except (ImportError, FloatingPointError):
            status = "analysis_unavailable"
    return Cohort(
        split=split,
        sources=len(samples),
        comparisons=sum(map(len, samples.values())),
        effect=effect,
        status=status,
        missing=tuple(missing),
        rows=tuple(rows),
    )


def recommendation(cohorts):
    eligible = all(
        c.status == "within_tolerance" and not any(r.failures for r in c.rows) for c in cohorts
    )
    return "human_review" if eligible else "withheld"


def compare_models(
    root: Path,
    plan: ReviewPlan,
    *,
    is_approved: Callable[[str], bool],
    read: Callable[[str], Playback | None],
    predict: Predictor,
    trace: Tracer | None = None,
) -> Report:
    """The host owns one stable evaluation directory and approved predictor per plan."""
    plan = ReviewPlan.model_validate(plan.model_dump())
    key = plan.fingerprint
    _require_approval(key, is_approved)
    kept = inspect_checkpoint(root / "kept", plan.kept)
    candidate = inspect_checkpoint(root / "candidate", plan.candidate)
    models = (kept, candidate)
    for model in models:
        if model.recipe.endpoint != "drop":
            raise ValueError("unsupported_endpoint")
        for item in model.recipe.pool.catalog:
            for source in plan.sources:
                matches = (
                    item.source == source.source,
                    item.group == source.group,
                    item.digest == source.recording_sha256,
                )
                if not any(matches):
                    continue
                if (
                    not all(matches)
                    or item.split != "validation"
                    or source.split != "validation"
                ):
                    raise ValueError("split_conflict")
    start = max(map(_history, models))
    end = max(m.recipe.lookahead for m in models)
    _require_approval(key, is_approved)
    _publish(root / "evaluation.used", key.encode(), conflict="evaluation_used")
    seen: set[Signal] = set()
    cohorts = []
    for split in ("development", "validation"):
        rows = []
        missing = []
        for source in plan.sources:
            if source.split != split:
                continue
            _require_approval(key, is_approved)
            playback = _call_provider("playback_unavailable", read, source.source)
            if playback is None:
                missing.append(source.source)
                continue
            playback = Playback.model_validate(playback.model_dump())
            if playback.recording_sha256 != source.recording_sha256:
                raise ValueError("recording_changed")
            truth = playback.truth
            frames = range(start, len(truth) - end)
            if playback.digest != source.digest or not frames:
                raise ValueError("invalid_playback")
            if truth in seen:
                raise ValueError("repeated_source")
            seen.add(truth)
            for trial, signal in enumerate((truth, *playback.perturbations)):
                if len(signal) != len(truth):
                    raise ValueError("invalid_playback")
                _require_approval(key, is_approved)
                rows.append(
                    _compare(
                        plan,
                        source.source,
                        trial,
                        signal,
                        truth,
                        frames,
                        kept,
                        candidate,
                        predict,
                        trace,
                    )
                )
        cohorts.append(_cohort(plan, split, rows, missing))
    outcome = recommendation(cohorts)
    _require_approval(key, is_approved)
    return Report(
        plan=key,
        kept=kept.model_revision,
        candidate=candidate.model_revision,
        kept_history=_history(kept),
        candidate_history=_history(candidate),
        kept_lookahead=kept.recipe.lookahead,
        candidate_lookahead=candidate.recipe.lookahead,
        control=plan.control,
        omitted_start=start,
        omitted_end=end,
        cohorts=tuple(cohorts),
        recommendation=outcome,
    )
