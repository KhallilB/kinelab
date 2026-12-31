from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest

from kinelab.balance import Example, Quota, Stratum, StudyPlan, check_balance

TURN = Stratum(role="lead", action="turn", identity="person-a")
STOP = replace(TURN, action="stop")
FOLLOW = replace(TURN, role="follow", identity="person-b")


def plan(*cells, **changes):
    params = {
        "quotas": tuple(Quota(stratum=c, study=2, control=2) for c in cells),
        "max_uses_per_source": 1,
        "mean_tolerance": 0.25,
        "dispersion_tolerance": 0.5,
        "zero_reference": "block",
    }
    return StudyPlan(**(params | changes))


def samples(cell=TURN, study=(1, 3), control=(1, 3), start=1):
    rows = [("study", v) for v in study] + [("control", v) for v in control]
    return [
        Example(stratum=cell, group=g, source_sha256=f"{n:064x}", value=v, label=f"clip-{n}")
        for n, (g, v) in enumerate(rows, start)
    ]


def test_balanced_at_both_limits():
    result = check_balance(plan(TURN), samples(study=(1, 4)))
    assert result.feasible
    assert result.rows[0].mean_gap == 0.25
    assert result.rows[0].dispersion_gap == 0.5


def test_every_missing_role_action_and_control_is_visible_together():
    sample = samples() + samples(STOP, study=(1,), control=(), start=5)
    result = check_balance(plan(TURN, STOP, FOLLOW), sample)
    assert not result.feasible
    assert [(r.stratum, r.study.missing, r.control.missing) for r in result.rows] == [
        (TURN, 0, 0),
        (STOP, 1, 2),
        (FOLLOW, 2, 2),
    ]


def test_relabeling_cannot_fill_a_quota():
    first, *controls = samples(study=(2,))
    aliases = [replace(first, label=f"alias-{n}") for n in range(9)]
    result = check_balance(plan(TURN, max_uses_per_source=10), [first, *aliases, *controls])
    row = result.rows[0]
    assert not result.feasible
    assert (row.study.distinct, row.study.repeated, row.study.missing) == (1, 9, 1)


def test_permitted_repeats_cannot_skew_matching():
    rows = samples()
    rows.extend(replace(rows[0], label=f"alias-{n}") for n in range(3))
    result = check_balance(plan(TURN, max_uses_per_source=4), rows)
    assert result.feasible
    assert result.rows[0].mean_gap == result.rows[0].dispersion_gap == 0


def test_reuse_cap_spans_controls_and_strata():
    rows = samples() + samples(STOP, start=5)
    rows[-1] = replace(rows[-1], source_sha256=rows[0].source_sha256)
    result = check_balance(plan(TURN, STOP), rows)
    assert not result.feasible
    assert [r.overused_sources for r in result.rows] == [1, 1]
    assert not check_balance(plan(TURN, STOP, max_uses_per_source=2), rows).feasible


def test_reuse_cannot_turn_a_study_source_into_its_own_control():
    rows = samples(control=())
    aliases = [replace(x, group="control", label=f"alias-{i}") for i, x in enumerate(rows)]
    result = check_balance(plan(TURN, max_uses_per_source=2), rows + aliases)
    assert not result.feasible
    assert result.rows[0].issues == ("shared_source",)
    assert result.rows[0].mean_gap is None


@pytest.mark.parametrize("other", [replace(TURN, identity="person-b"), STOP])
def test_reuse_cannot_fill_two_independent_strata(other):
    rows = samples() + samples(other)
    result = check_balance(plan(TURN, other, max_uses_per_source=2), rows)
    assert not result.feasible
    assert [r.issues for r in result.rows] == [("shared_source",), ("shared_source",)]


@pytest.mark.parametrize(
    "study,control,policy,issues",
    [
        ((0, 4), (1, 3), "block", ("dispersion_gap",)),
        ((2, 4), (1, 3), "block", ("mean_gap",)),
        ((2, 2), (2, 2), "block", ("zero_dispersion",)),
        ((2, 2), (2, 2), "exact", ()),
        ((1, 3), (2, 2), "exact", ("zero_dispersion",)),
        ((-1, 1), (-1, 1), "block", ("zero_mean",)),
        ((0, 2), (-1, 1), "exact", ("zero_mean",)),
    ],
)
def test_match_uses_declared_limits_and_zero_rule(study, control, policy, issues):
    result = check_balance(plan(TURN, zero_reference=policy), samples(TURN, study, control))
    assert result.rows[0].issues == issues
    assert result.feasible == (not issues)


def test_unplanned_identity_cannot_replace_a_missing_identity():
    rows = samples(replace(TURN, identity="person-b"))
    result = check_balance(plan(TURN), rows)
    assert not result.feasible
    assert result.unplanned == 4
    assert result.rows[0].study.missing == 2


def test_conflicting_aliases_cannot_choose_the_best_value():
    rows = samples()
    rows.append(replace(rows[0], label="alias", value=10))
    result = check_balance(plan(TURN, max_uses_per_source=2), rows)
    assert not result.feasible
    assert result.rows[0].issues == ("conflicting_source",)


def test_plan_rejects_ambiguous_quotas_and_undefined_limits():
    with pytest.raises(ValueError):
        plan(TURN, TURN)
    with pytest.raises(ValueError):
        plan(TURN, mean_tolerance=float("nan"))
    with pytest.raises(ValueError):
        plan(TURN, max_uses_per_source=0)


@pytest.mark.parametrize(
    "study,control,issues",
    [
        ((2**53 + 1, 2**53 + 1), (2**53, 2**53), ("mean_gap",)),
        ((2**53, 2**53 + 1), (2**53, 2**53), ("mean_gap", "zero_dispersion")),
        ((-(2**53) - 1, 2**53 + 1), (-(2**53), 2**53), ("dispersion_gap",)),
    ],
)
def test_exact_matching_preserves_integer_differences(study, control, issues):
    exact = plan(TURN, mean_tolerance=0, dispersion_tolerance=0, zero_reference="exact")
    result = check_balance(exact, samples(TURN, study, control))
    assert result.rows[0].issues == issues


def test_large_opposite_means_have_a_finite_relative_gap():
    rows = samples(study=(1e308, 1e308), control=(-1e308, -1e308))
    result = check_balance(plan(TURN, mean_tolerance=2, zero_reference="exact"), rows)
    assert result.rows[0].mean_gap == 2
    assert result.feasible


@pytest.mark.parametrize("value", [Fraction(2**53 + 1), Decimal(2**53 + 1)])
def test_reject_unsupported_numbers_before_coercion(value):
    with pytest.raises(ValueError):
        samples(study=(value,))
    with pytest.raises(ValueError):
        plan(TURN, mean_tolerance=value)
    with pytest.raises(ValueError):
        plan(TURN, dispersion_tolerance=value)


@pytest.mark.parametrize(
    "study,control,issue",
    [
        ((2**53 + 5,) * 2, (1, 1), "mean_gap"),
        ((-(2**53 + 5), 2**53 + 5), (-1, 1), "dispersion_gap"),
    ],
)
def test_integer_limits_cannot_round_up(study, control, issue):
    limit = 2**53 + 3
    protocol = plan(
        TURN, mean_tolerance=limit, dispersion_tolerance=limit, zero_reference="exact"
    )
    result = check_balance(protocol, samples(study=study, control=control))
    assert result.rows[0].issues == (issue,)
