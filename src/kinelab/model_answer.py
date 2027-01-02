"""Read an independently approved model report alongside a review."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from pydantic import TypeAdapter

from .comparisons.context import ReviewConnection
from .model_review import Cohort, Report, recommendation
from .pairing import Identifier

_identifier = TypeAdapter(Identifier)


def _checked_sources(cohort: Cohort, *, has_control: bool) -> set[str]:
    if cohort.status not in {
        "within_tolerance",
        "regression",
        "insufficient",
        "missing_source",
        "analysis_unavailable",
    }:
        raise ValueError
    if bool(cohort.missing) != (cohort.status == "missing_source") or (
        cohort.effect is None
    ) != (cohort.status in {"missing_source", "analysis_unavailable"}):
        raise ValueError
    missing = {_identifier.validate_python(name) for name in cohort.missing}
    trials = {(row.source, row.trial) for row in cohort.rows if row.trial > 0}
    sources = {name for name, _ in trials}
    untouched = {row.source for row in cohort.rows if row.trial == 0}
    if (
        sources != untouched
        or not (sources or missing)
        or len(missing) != len(cohort.missing)
        or sources & missing
        or len(sources) != cohort.sources
        or len(trials) != cohort.comparisons
        or len(trials) + len(sources) != len(cohort.rows)
    ):
        raise ValueError
    for row in cohort.rows:
        if (row.control is not None) != has_control:
            raise ValueError
        if row.authority.interval_id is not None:
            _identifier.validate_python(row.authority.interval_id)
        failures = set(row.failures) - {
            "peak_loss",
            "untouched_loss",
            "control_loss",
            "missing_control",
        }
        expected = (
            set()
            if row.authority.status in {"verified", "inapplicable"}
            else {row.authority.status}
        )
        if failures != expected:
            raise ValueError
    return sources | missing


@dataclass(frozen=True)
class ModelGrant:
    caller: str
    project: str
    selection: str
    evidence_revision: str
    turn_ref: str
    digest: str
    epoch: int


@dataclass(frozen=True)
class ApprovedModel:
    """The host advances revision on any caller, approval or source change, including regrant."""

    connection: ReviewConnection
    grant: ModelGrant
    current: Callable[[], ModelGrant | None]
    revision: Callable[[], int | None]
    load: Callable[[], bytes]

    def _allowed(self):
        pin = self.grant
        review = self.connection.get_review()
        live = self.current()
        if not (
            pin.caller.strip()
            and review["status"] == "ready"
            and review["project"] == pin.project
            and review["selection"] == pin.selection
            and review["evidence_revision"] == pin.evidence_revision
            and review["turn_ref"] == pin.turn_ref
            and isinstance(live, ModelGrant)
            and type(live.epoch) is int
            and live == pin
        ):
            return False
        epoch = self.revision()
        return (
            type(epoch) is type(pin.epoch) is int
            and epoch == pin.epoch >= 0
            and self.connection.same_turn(pin.turn_ref)
        )

    def read(self, connection: ReviewConnection, *, turn_ref: str, view: str = "summary"):
        denied = {
            "status": "unavailable",
            "next_step": "Ask the operator to check the saved comparison and reopen the review.",
        }
        try:
            if (
                connection is not self.connection
                or turn_ref != self.grant.turn_ref
                or view not in ("summary", "validation")
                or not self._allowed()
            ):
                return denied
            data = self.load()
            if sha256(data).hexdigest() != self.grant.digest:
                return denied
            report = Report.model_validate_json(data)
            development, validation = (
                _checked_sources(c, has_control=report.control is not None)
                for c in report.cohorts
            )
            if (
                [c.split for c in report.cohorts] != ["development", "validation"]
                or development & validation
                or recommendation(report.cohorts) != report.recommendation
            ):
                return denied
            result = _answer(report, view)
            if not self._allowed() or self.load() != data or not self._allowed():
                return denied
            return {"status": "ready", "turn_ref": turn_ref, **result}
        except Exception:  # noqa: BLE001 - Host errors may expose private grant details.
            return denied


def _answer(report: Report, view: str):
    answer = {
        "scope": "Separate saved model comparison. It cannot explain the selected stop.",
        "metric": "Absolute error in scalar units. Lower is better.",
    }
    if view == "validation":
        validation = report.cohorts[1]
        rows = validation.rows
        trials = [row for row in rows if row.trial]
        trial = next((r for r in trials if r.failures), trials[0] if trials else None)
        untouched = next(
            (r for r in rows if trial and r.source == trial.source and r.trial == 0), None
        )
        return answer | {
            "split": "validation",
            "recommendation": report.recommendation,
            "perturbation": trial.model_dump(mode="json") if trial else None,
            "untouched": untouched.model_dump(mode="json") if untouched else None,
            "missing": list(validation.missing),
            "peaks": "Each peak gives both errors at that model's worst frame.",
        }
    return answer | {
        "effect_definition": (
            "Candidate minus kept mean absolute error. Positive is worse. "
            "Average perturbations per recording, then average recordings."
        ),
        "support": (
            "Sources are independent recordings. Repeated comparisons on a recording "
            "do not increase the independent count."
        ),
        "context": (
            "Lookahead counts future frames. The mean control, when present, "
            "uses the candidate's window."
        ),
        "follow_up": {"tool": "model_comparison", "view": "validation"},
        **report.model_dump(mode="json", exclude={"cohorts", "plan", "kept", "candidate"}),
        "cohorts": [
            c.model_dump(mode="json", exclude={"rows"})
            | {"failures": sorted({failure for row in c.rows for failure in row.failures})}
            for c in report.cohorts
        ],
    }
