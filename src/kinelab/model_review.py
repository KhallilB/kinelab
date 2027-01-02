"""Compare two saved predictors on one approved scalar playback collection."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from statistics import mean
from typing import Literal, Self

from pydantic import Field, FiniteFloat, TypeAdapter, computed_field, model_validator

from .admission import Admission
from .authority import AuthorityPolicy, AuthorityResult, Trace, check_authority
from .event_list import DisplayedSample, EventList, WindowRef
from .films.review import Film, SamplePrediction
from .motion_training import JointPrediction, MotionStudy, StudyPlan
from .observations import PlannedMetric
from .pairing import Digest, Identifier
from .preview import _call_provider, _fingerprint, _require_approval
from .profile_motion import Pose
from .publication import _publish
from .reconstruction import MotionHost, Reconstruction
from .regression import MetricResult, MetricRule, _evaluate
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


class JointPair(_Record):
    baseline: JointPrediction
    candidate: JointPrediction

    @computed_field
    @property
    def solved(self) -> tuple[Pose, Pose]:
        return self.playback(self.baseline), self.playback(self.candidate)

    def playback(self, prediction):
        pose = prediction.sample.pose
        joint = prediction.plan.evidence.joint
        positions = dict(pose.positions)
        positions[joint] = (*positions[joint][:2], prediction.value)
        return pose.model_copy(update={"positions": positions})


class MotionReport(_Record):
    samples: tuple[JointPair, ...]
    metric: MetricResult


@dataclass(frozen=True)
class MotionExperiment:
    study: MotionStudy
    root: Path
    plan: StudyPlan
    baseline: CheckpointRef
    candidate: CheckpointRef
    hosts: tuple[MotionHost, ...]

    def _cohort(self) -> tuple[Reconstruction, ...]:
        self.study._current(self.plan)
        train = self.plan.evidence.review.segment.start
        cohort = tuple(b for b in self.plan.recipe.pool.catalog if b.split == "validation")
        if (
            not cohort
            or len(cohort) != len(self.hosts)
            or self.baseline.step >= self.candidate.step
        ):
            raise ValueError("incomplete_comparison")
        admission = Admission(self.study.policy, self.study._identify)
        admission.approve(tuple(b.source for b in cohort), "evaluate", "validation")
        results = []
        owners = {}
        for b, host in zip(cohort, self.hosts, strict=True):
            if any(owners.setdefault(subject, b.group) != b.group for subject in b.subjects):
                raise ValueError("repeated_subject")
            result = host.last
            if result is None:
                raise ValueError("missing_sample")
            media = result.track.media
            ref = media.reference
            if (
                ref.source_id != b.source
                or media.source_sha256 != b.digest
                or result.track.actor not in b.subjects
                or (ref.project, ref.units, ref.space, ref.skeleton)
                != (train.project, train.units, train.space, train.skeleton)
                or self.plan.evidence.joint not in result.pose.positions
            ):
                raise ValueError("sample_changed")
            results.append(result)
        return tuple(results)

    def fingerprint(self):
        return self._key(self._cohort())

    def _key(self, samples):
        return _fingerprint(
            [
                "joint-z-error-v1",
                self.plan.model_dump(),
                self.baseline.model_dump(),
                self.candidate.model_dump(),
                [s.model_dump() for s in samples],
                [h.dependencies() for h in self.hosts],
            ]
        )

    def _check(self, key, samples):
        if self._key(samples) != key or samples != self._cohort():
            raise ValueError("comparison_changed")
        _require_approval(key, self.study.approved)

    def _report(self, key):
        samples = self._cohort()
        self._check(key, samples)
        pairs = []
        groups = {}
        joint = self.plan.evidence.joint
        catalog = {b.source: b.group for b in self.plan.recipe.pool.catalog}
        for sample in samples:
            old, new = (
                self.study._predict(self.root, self.plan, pin, sample=sample)
                for pin in (self.baseline, self.candidate)
            )
            pairs.append(JointPair(baseline=old, candidate=new))
            truth = Fraction(sample.pose.positions[joint][2])
            delta = abs(Fraction(new.value) - truth) - abs(Fraction(old.value) - truth)
            groups.setdefault(catalog[sample.track.media.reference.source_id], []).append(delta)
        metric = PlannedMetric(
            metric_id="joint-z-error",
            unit=self.plan.evidence.review.segment.start.units,
            baseline_run_id=self.baseline.digest,
            definition_sha256=sha256(b"absolute joint z error v1").hexdigest(),
        )
        rule = MetricRule(
            metric_id=metric.metric_id,
            direction="lower",
            tolerance=0,
            minimum_support=2,
            decision="mean_loss",
        )
        try:
            result = _evaluate(metric, rule, groups, 0)
        except ImportError:
            raise ValueError("analysis_unavailable") from None
        except FloatingPointError:
            raise ValueError("nonfinite_interval") from None
        report = MotionReport(samples=tuple(pairs), metric=result)
        self._check(key, samples)
        return report

    def save(self, key):
        report = self._report(key)
        return _publish(
            self.root / key, report.model_dump_json().encode(), conflict="comparison_exists"
        )

    def reopen(self, key):
        report = self._report(key)
        if (self.root / key).read_bytes() != report.model_dump_json().encode():
            raise ValueError("comparison_changed")
        return report

    def playback(self, key, film: Film, frame: int) -> tuple[Pose, Pose]:
        current, pair = self._resolve(key, film.play_id)
        if current != film or type(frame) is not int or frame != current.prediction.first_frame:
            raise ValueError("playback_changed")
        return pair.solved

    def viewer(self, key, film, frame):
        from .film_view import sample_page

        poses = self.playback(key, film, frame)
        page = sample_page(
            film, poses, self.plan.evidence.joint, self.plan.evidence.review.segment.start.units
        )
        return _publish(self.root / film.viewer, page.encode(), conflict="viewer_exists")

    def film(self, key, name):
        return self._resolve(key, name)[0]

    def _resolve(self, key, name):
        report = self.reopen(key)
        (pair,) = (
            p
            for p in report.samples
            if p.candidate.sample.track.media.reference.source_id == name
        )
        pred = pair.candidate
        media = pred.sample.track.media
        ref = media.reference
        sample = DisplayedSample(
            displayed_sample=ref.frame, source_tick=ref.frame, seconds=media.seconds
        )
        events = EventList(
            window=WindowRef(
                project=ref.project,
                recording_id=name,
                revision=ref.revision,
                interval_id=ref.sequence_id,
            ),
            source_timebase=ref.timebase,
            samples=(sample,),
        )
        film = Film(
            play_id=name,
            title="Joint comparison",
            description="One solved sample",
            source_sha256=media.source_sha256,
            evidence_revision=sha256(report.model_dump_json().encode()).hexdigest(),
            frames=media.frames,
            fps=Fraction(ref.timebase.denominator, ref.timebase.numerator),
            events=events,
            finding=f"Frame {ref.frame}, {self.plan.evidence.joint} z in {ref.units}. Baseline {pair.baseline.value}, candidate {pred.value}.",
            prediction=SamplePrediction(
                sample_only=True,
                first_frame=ref.frame,
                checkpoint_sha256=pred.checkpoint_sha256,
                rollout_sha256=_fingerprint(pair.playback(pred).model_dump()),
                run_ref=key,
            ),
        )

        return film, pair

    def _assignment(self, key):
        report = self.reopen(key)
        path = self.root / (key + ".order")
        if not path.exists() and not (self.root / (key + ".vote")).exists():
            _publish(path, token_hex(16).encode(), conflict="already_assigned")
        token = path.read_text()
        if len(token) != 32 or bytes.fromhex(token).hex() != token:
            raise ValueError("invalid_assignment")
        return report, _fingerprint([key, token]), bool(int(token, 16) % 2)

    def blind(self, key):
        report, token, left = self._assignment(key)
        return token, tuple(p.solved[:: 1 if left else -1] for p in report.samples)

    def decide(self, key, blind, side):
        if side not in ("left", "right") or blind != self.blind(key):
            raise ValueError("invalid_choice")
        _, token, left = self._assignment(key)
        if token != blind[0]:
            raise ValueError("assignment_changed")
        choice = "candidate" if (side == "right") == left else "baseline"
        receipt = token_hex(32)
        _publish(
            self.root / (key + ".vote"),
            (_fingerprint([token, choice]) + "." + _fingerprint([key, receipt])).encode(),
            conflict="already_decided",
        )

        return receipt

    def choice(self, key):
        self.reopen(key)
        if (self.root / (key + ".withdrawn")).exists():
            return None
        vote, _ = (self.root / (key + ".vote")).read_text().split(".")
        _, token, _ = self._assignment(key)
        for choice in ("baseline", "candidate"):
            if vote == _fingerprint([token, choice]):
                return choice
        raise ValueError("invalid_choice")

    def withdraw(self, key, receipt):
        if (
            type(key) is not str
            or len(key) != 64
            or bytes.fromhex(key).hex() != key
            or type(receipt) is not str
        ):
            raise ValueError("invalid_receipt")
        _, expected = (self.root / (key + ".vote")).read_text().split(".")
        if expected != _fingerprint([key, receipt]):
            raise PermissionError("invalid_receipt")
        _publish(self.root / (key + ".withdrawn"), b"withdrawn", conflict="already_withdrawn")
