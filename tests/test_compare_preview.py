from dataclasses import replace
from fractions import Fraction
from hashlib import sha256

import pytest

from kinelab.admission import Admission, Policy, Source
from kinelab.compare_preview import (
    ComparisonPlan,
    ComparisonRequest,
    ExportChoice,
    PlannedSample,
    preview_comparison,
)
from kinelab.pairing import Coverage

_PROFILE = b"""schema = "mapping-v1"
source_unit = "cm"
target_unit = "m"
conversion = "cm_to_m"
timebase = {numerator = 1, denominator = 60}

[columns]
interval_id = "clip"
metric_id = "measure"
tick = "frame"
value = "distance"
unit = "units"
"""
_OTHER_PROFILE = (
    _PROFILE.replace(b'"cm"', b'"m"')
    .replace(b"cm_to_m", b"identity")
    .replace(b"60", b"30")
    .replace(b'"clip"', b'"window"')
)
_BASELINE = b"clip,measure,frame,distance,units\n001,stride,4,75,cm\n001,stride,8,50,cm\nwalk,stride,6,30,cm\n"
_CANDIDATE = b"window,measure,frame,distance,units\n001,stride,2,0.8,m\n001,stride,4,0.6,m\nwalk,stride,3,0.2,m\n"


@pytest.fixture
def exports(tmp_path):
    names = {
        "original": _BASELINE,
        "revised": _CANDIDATE,
        "original-profile": _PROFILE,
        "revised-profile": _OTHER_PROFILE,
    }
    files = {name: tmp_path / f"{name}.input" for name in names}
    for name, path in files.items():
        path.write_bytes(names[name])
    request = ComparisonRequest(
        project="movement",
        plan_id="stride-review",
        plan=Coverage(
            schema="coverage-v1",
            split="test",
            dataset_sha256="0" * 64,
            evaluator_sha256="1" * 64,
            windows=["001", "walk"],
        ),
        samples=(
            PlannedSample(
                interval_id="001", metric_id="stride", unit="m", seconds=Fraction(1, 15)
            ),
            PlannedSample(
                interval_id="001", metric_id="stride", unit="m", seconds=Fraction(2, 15)
            ),
            PlannedSample(
                interval_id="walk", metric_id="stride", unit="m", seconds=Fraction(1, 10)
            ),
        ),
        baseline=ExportChoice(
            source_id="original",
            mapping_id="original-profile",
            source_sha256=sha256(_BASELINE).hexdigest(),
            dataset_sha256="0" * 64,
            evaluator_sha256="1" * 64,
        ),
        candidate=ExportChoice(
            source_id="revised",
            mapping_id="revised-profile",
            source_sha256=sha256(_CANDIDATE).hexdigest(),
            dataset_sha256="0" * 64,
            evaluator_sha256="1" * 64,
        ),
    )
    return request, files


def _policy(files):
    participants = frozenset({"synthetic"})
    return Policy(
        "synthetic-v1",
        participants,
        tuple(
            Source(name, _digest(path), frozenset({"preview"}), participants, "test", ())
            for name, path in files.items()
        ),
    )


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _pin_new_exports(request, files, *roles):
    choices = {}
    for role in roles:
        choice = getattr(request, role)
        choices[role] = choice.model_copy(
            update={"source_sha256": _digest(files[choice.source_id])}
        )
    return request.model_copy(update=choices)


def _approved_plan(request):
    return ComparisonPlan(
        project=request.project,
        plan_id=request.plan_id,
        plan=request.plan,
        samples=request.samples,
    )


def _preview(request, files):
    policy = _policy(files)
    gate = Admission(lambda: policy, lambda name: _digest(files[name]))
    return preview_comparison(
        request,
        approved_project="movement",
        approved_plan=_approved_plan(request),
        gate=gate,
        read=lambda name: files[name].read_bytes(),
    )


def test_preview_keeps_roles_and_exact_mapping_consequences(exports):
    request, files = exports
    before = {name: path.read_bytes() for name, path in files.items()}
    result = _preview(request, files)
    assert result.status == "matched"
    assert result.choices.plan_id == "stride-review"
    assert result.baseline.choice.source_id == "original"
    assert result.candidate.choice.source_id == "revised"
    assert result.baseline.profile.source_unit == "cm"
    assert result.baseline.profile.target_unit == "m"
    assert result.baseline.profile.timebase.denominator == 60
    assert result.candidate.profile.timebase.denominator == 30
    assert (
        result.baseline.seconds
        == result.candidate.seconds
        == (Fraction(1, 15), Fraction(1, 10), Fraction(2, 15))
    )
    assert set(result.mapping_changes) == {"columns", "source_unit", "conversion", "timebase"}
    assert result.matched_samples == 3
    assert result.excluded_samples == 0
    reversed_request = request.model_copy(
        update={"baseline": request.candidate, "candidate": request.baseline}
    )
    swapped = _preview(reversed_request, files)
    assert swapped.status == "matched"
    assert swapped.baseline.choice == result.candidate.choice
    assert swapped.candidate.choice == result.baseline.choice
    assert {name: path.read_bytes() for name, path in files.items()} == before
    assert set(files["original"].parent.iterdir()) == set(files.values())


@pytest.mark.parametrize("omitted", ["walk", "second_sample"])
def test_identical_omissions_still_block_the_frozen_plan(exports, omitted):
    request, files = exports
    baseline_line, candidate_line = (
        (b"walk,stride,6,30,cm\n", b"walk,stride,3,0.2,m\n")
        if omitted == "walk"
        else (b"001,stride,8,50,cm\n", b"001,stride,4,0.6,m\n")
    )
    files["original"].write_bytes(_BASELINE.replace(baseline_line, b""))
    files["revised"].write_bytes(_CANDIDATE.replace(candidate_line, b""))
    request = _pin_new_exports(request, files, "baseline", "candidate")
    result = _preview(request, files)
    assert result.status == "blocked"
    assert result.matched_samples == 2
    assert result.missing_samples == 1
    assert (
        result.coverage.baseline.missing
        == result.coverage.candidate.missing
        == (omitted == "walk")
    )


def test_bad_candidate_unit_preserves_valid_choices_for_retry(exports):
    request, files = exports
    files["revised"].write_bytes(_CANDIDATE.replace(b"0.8,m", b"0.8,synthetic-unapproved"))
    request = _pin_new_exports(request, files, "candidate")
    result = _preview(request, files)
    assert (result.status, result.code, result.role, result.field, result.row) == (
        "invalid",
        "unit_mismatch",
        "candidate",
        "unit",
        2,
    )
    assert (
        result.next_step
        == "Correct the candidate unit to match its approved mapping and have the corrected export approved before retrying."
    )
    assert result.choices == request
    assert result.baseline.choice == request.baseline
    assert result.candidate is None

    files["revised"].write_bytes(_CANDIDATE)
    corrected = _pin_new_exports(result.choices, files, "candidate")
    assert corrected.baseline == request.baseline
    assert _preview(corrected, files).status == "matched"
    assert set(files["original"].parent.iterdir()) == set(files.values())


def test_joint_admission_denies_before_either_export_is_read(exports):
    request, files = exports
    approved = _policy(files)
    denied = replace(
        approved,
        sources=tuple(item for item in approved.sources if item.id != "revised-profile"),
    )

    def unexpected_read(_):
        pytest.fail("read before joint approval")

    gate = Admission(lambda: denied, unexpected_read)
    result = preview_comparison(
        request,
        approved_project="movement",
        approved_plan=_approved_plan(request),
        gate=gate,
        read=unexpected_read,
    )
    assert (result.status, result.code) == ("denied", "unknown_source")
    assert result.baseline is result.candidate is None


def test_changed_profile_is_stale_against_admitted_digest(exports):
    request, files = exports
    policy = _policy(files)
    gate = Admission(lambda: policy, lambda name: _digest(files[name]))
    files["revised-profile"].write_bytes(_OTHER_PROFILE.replace(b"30", b"24"))
    result = preview_comparison(
        request,
        approved_project="movement",
        approved_plan=_approved_plan(request),
        gate=gate,
        read=lambda name: files[name].read_bytes(),
    )
    assert (result.status, result.code) == ("stale", "stale_input")
    assert result.baseline is result.candidate is None


def test_changed_plan_evaluator_cannot_supply_export_context(exports):
    request, files = exports
    plan = request.plan.model_copy(update={"evaluator_sha256": "2" * 64})
    result = _preview(request.model_copy(update={"plan": plan}), files)
    assert (result.status, result.code) == ("blocked", "context_mismatch")
    assert result.coverage.baseline.changed == ("evaluator_sha256",)
    assert result.coverage.candidate.changed == ("evaluator_sha256",)
    assert "dataset and evaluator" in result.next_step


def test_candidate_evaluator_differs_from_frozen_plan(exports):
    request, files = exports
    candidate = request.candidate.model_copy(update={"evaluator_sha256": "2" * 64})
    result = _preview(request.model_copy(update={"candidate": candidate}), files)
    assert (result.status, result.code, result.role) == (
        "blocked",
        "context_mismatch",
        "candidate",
    )
    assert result.coverage.baseline.changed == ()
    assert result.coverage.candidate.changed == ("evaluator_sha256",)


def test_newly_admitted_source_requires_context_for_its_digest(exports):
    request, files = exports
    files["revised"].write_bytes(_CANDIDATE.replace(b"0.8,m", b"0.9,m"))
    policy = _policy(files)
    gate = Admission(lambda: policy, lambda name: _digest(files[name]))
    reads = []

    def read(name):
        reads.append(name)
        return files[name].read_bytes()

    result = preview_comparison(
        request,
        approved_project="movement",
        approved_plan=_approved_plan(request),
        gate=gate,
        read=read,
    )
    assert (result.status, result.code, result.role) == (
        "stale",
        "source_context_stale",
        "candidate",
    )
    assert result.choices == request
    assert reads == []


@pytest.mark.parametrize("edit", ["omit", "time", "unit"])
def test_preview_rejects_an_edited_approved_sample_cohort(exports, edit):
    approved, files = exports
    if edit == "omit":
        files["original"].write_bytes(_BASELINE.replace(b"001,stride,8,50,cm\n", b""))
        files["revised"].write_bytes(_CANDIDATE.replace(b"001,stride,4,0.6,m\n", b""))
        samples = approved.samples[::2]
    else:
        update = {"unit": "cm"} if edit == "unit" else {"seconds": Fraction(1, 12)}
        samples = (approved.samples[0].model_copy(update=update), *approved.samples[1:])
    request = _pin_new_exports(
        approved.model_copy(update={"samples": samples}), files, "baseline", "candidate"
    )

    def unexpected_access():
        pytest.fail("admission attempted before frozen plan verification")

    gate = Admission(unexpected_access, lambda name: _digest(files[name]))
    result = preview_comparison(
        request,
        approved_project="movement",
        approved_plan=_approved_plan(approved),
        gate=gate,
        read=lambda name: files[name].read_bytes(),
    )
    assert (result.status, result.code) == ("denied", "plan_mismatch")
