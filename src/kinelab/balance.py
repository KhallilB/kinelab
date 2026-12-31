"""Dry comparison of a proposed study sample with matched controls."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from statistics import mean, pvariance
from typing import Annotated, Literal

from pydantic import BeforeValidator, ConfigDict, Field, FiniteFloat, PositiveInt
from pydantic.dataclasses import dataclass as validated

from .pairing import Digest, Identifier

_STRICT = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


def _number(value: object) -> int | float:
    if type(value) not in (int, float):
        raise ValueError("Use an integer or finite float.")
    return value


_Number = Annotated[int | FiniteFloat, BeforeValidator(_number)]
_Tolerance = Annotated[_Number, Field(ge=0)]


@validated(frozen=True, config=_STRICT)
class Stratum:
    role: Identifier
    action: Identifier
    identity: Identifier


@validated(frozen=True, config=_STRICT)
class Quota:
    stratum: Stratum
    study: PositiveInt
    control: PositiveInt


@validated(frozen=True, config=_STRICT)
class StudyPlan:
    """The quotas enumerate the entire roster and its required actions."""

    quotas: tuple[Quota, ...]
    max_uses_per_source: PositiveInt
    mean_tolerance: _Tolerance
    dispersion_tolerance: _Tolerance
    zero_reference: Literal["block", "exact"]

    def __post_init__(self):
        if not self.quotas or len({q.stratum for q in self.quotas}) != len(self.quotas):
            raise ValueError("Specify one quota per planned stratum.")


@validated(frozen=True, config=_STRICT)
class Example:
    """Use the original recording digest for every rendering of a source."""

    stratum: Stratum
    group: Literal["study", "control"]
    source_sha256: Digest
    value: _Number
    label: Identifier


@dataclass(frozen=True)
class Supply:
    requested: int
    distinct: int
    repeated: int

    @property
    def missing(self) -> int:
        return max(0, self.requested - self.distinct)


@dataclass(frozen=True)
class BalanceRow:
    stratum: Stratum
    study: Supply
    control: Supply
    overused_sources: int
    mean_gap: Decimal | None
    dispersion_gap: Decimal | None
    issues: tuple[str, ...]


@dataclass(frozen=True)
class Balance:
    rows: tuple[BalanceRow, ...]
    unplanned: int

    @property
    def feasible(self) -> bool:
        return not self.unplanned and all(
            not (row.study.missing or row.control.missing or row.overused_sources or row.issues)
            for row in self.rows
        )


def _relative_gap(ratio: Fraction, metric: str) -> Decimal:
    with localcontext(Context(prec=28)):
        delta = Decimal(abs(ratio.numerator - ratio.denominator)) / ratio.denominator
        if metric == "dispersion":
            # Rationalize |sqrt(ratio) - 1| to preserve differences near one.
            return delta / (1 + (Decimal(ratio.numerator) / ratio.denominator).sqrt())
        return delta


def _check_stratum(
    plan: StudyPlan, quota: Quota, sample: list[Example], uses: Counter[str], shared: set[str]
) -> BalanceRow:
    values: dict[str, dict[str, Fraction]] = {"study": {}, "control": {}}
    counts = Counter()
    conflicts = False
    for example in sample:
        counts[example.group] += 1
        group = values[example.group]
        value = Fraction(example.value)
        if group.setdefault(example.source_sha256, value) != value:
            conflicts = True

    study, control = values["study"], values["control"]
    sources = study.keys() | control.keys()
    overused = sum(uses[key] > plan.max_uses_per_source for key in sources)
    issues = []

    def compare(
        metric: str, observed: Fraction, reference: Fraction, tolerance: _Tolerance
    ) -> Decimal | None:
        if reference == 0:
            if plan.zero_reference == "block" or observed != 0:
                issues.append(f"zero_{metric}")
            return None
        ratio = observed / reference
        limit = Fraction(tolerance)
        # Compare variances against squared SD bounds before rounding the displayed gap.
        if metric == "dispersion":
            matched = max(0, 1 - limit) ** 2 <= ratio <= (1 + limit) ** 2
        else:
            matched = abs(ratio - 1) <= limit
        if not matched:
            issues.append(f"{metric}_gap")
        return _relative_gap(ratio, metric)

    mean_gap = dispersion_gap = None
    if conflicts:
        issues.append("conflicting_source")
    if not shared.isdisjoint(sources):
        issues.append("shared_source")
    if not issues and study and control:
        mean_gap = compare(
            "mean", mean(study.values()), mean(control.values()), plan.mean_tolerance
        )
        dispersion_gap = compare(
            "dispersion",
            pvariance(study.values()),
            pvariance(control.values()),
            plan.dispersion_tolerance,
        )
    return BalanceRow(
        quota.stratum,
        Supply(quota.study, len(study), counts["study"] - len(study)),
        Supply(quota.control, len(control), counts["control"] - len(control)),
        overused,
        mean_gap,
        dispersion_gap,
        tuple(issues),
    )


def check_balance(plan: StudyPlan, examples: Iterable[Example]) -> Balance:
    """Compare mean and population SD relative to matched controls in each stratum."""
    by_stratum = defaultdict(list)
    uses = Counter()
    owners = {}
    shared = set()
    for example in examples:
        by_stratum[example.stratum].append(example)
        source = example.source_sha256
        uses[source] += 1
        # Reuse within one quota never supplies independent evidence for another.
        owner = (example.stratum, example.group)
        if owners.setdefault(source, owner) != owner:
            shared.add(source)

    rows = tuple(
        _check_stratum(plan, quota, by_stratum.pop(quota.stratum, []), uses, shared)
        for quota in plan.quotas
    )
    return Balance(rows, sum(map(len, by_stratum.values())))
