from runpy import run_path

import pytest

from kinelab.character_cohort import Actor, Appearance, Clip, CohortPlan, compare_character
from kinelab.pairing import Coverage

motion = run_path("src/kinelab/test_profile_motion.py")
context = {"split": "demo", "dataset_sha256": "d" * 64, "evaluator_sha256": "e" * 64}


def recording(name, start=11, end=11):
    hold = motion["protect"]("hold", start, end, rig="figure")
    profile = hold.profile.model_copy(
        update={"subject": "courier", "recording_id": name, "source_id": f"source-{name}"}
    )
    return motion["plan"](3, hold.model_copy(update={"profile": profile}))


def cohort(*plans):
    return CohortPlan(
        original="a" * 64,
        motions=plans,
        coverage=Coverage.model_validate(
            {
                "schema": "coverage-v1",
                **context,
                "windows": [p.intervals[0].profile.recording_id for p in plans],
            }
        ),
    )


def clip(plan, *xs):
    source = plan.intervals[0].profile

    def actor(name, coordinates):
        stream = motion["evaluate"](plan, [(x, 0, 0) for x in coordinates])
        if plan.hz == 15:
            poses = tuple(
                p.model_copy(update={"tick": tick})
                for p, tick in zip(stream.poses, (20, 22, 24), strict=True)
            )
            stream = stream.model_copy(update={"poses": poses})
        return Actor(character=name, rig="figure", evaluation=stream)

    courier = actor("courier", xs)
    others = actor("driver", (0, 0, 0)), actor("guide", (0, 0, 0))
    return Clip(
        source_id=source.source_id,
        recording_id=source.recording_id,
        lineup=(courier, *others) if source.recording_id == "first" else (*others, courier),
    )


def compare(plan, left, right, **updates):
    original = Appearance(**context, appearance="a" * 64, clips=left)
    draft = Appearance(**context, appearance="c" * 64, parent="b" * 64, clips=right)
    return compare_character(
        plan, original, draft.model_copy(update=updates), approved=plan.fingerprint
    )


def test_follow_the_courier_across_slots_and_reopen_the_largest_change():
    first, last = recording("first"), recording("last")
    left = (clip(first, 0, 1, 2), clip(last, 0, 7, 8))
    right = (clip(last, 5, 7, 11), clip(first, 0, 1, 2))
    result = compare(cohort(first, last), left, right)
    assert result.status == "measured" and result.coverage.expected == 2
    assert (result.character, result.original, result.parent, result.draft) == (
        "courier",
        "a" * 64,
        "b" * 64,
        "c" * 64,
    )
    assert [row.moved_less for row in result.transitions] == [
        "equal",
        "equal",
        "draft",
        "original",
    ]
    entry, exit_step = result.transitions[-2:]
    assert (entry.original, entry.draft, entry.unit) == (7, 2, "cm")
    assert (exit_step.original, exit_step.draft, exit_step.unit) == (1, 4, "cm")
    assert result.worst == entry and entry.difference == 5
    cite = entry.citation
    assert (cite.source_id, cite.recording_id, cite.point, cite.interval_id) == (
        "source-last",
        "last",
        "hand",
        "hold",
    )
    assert (cite.side, cite.samples, cite.ticks) == ("entry", (0, 1), (10, 11))
    assert (exit_step.citation.side, exit_step.citation.samples, exit_step.citation.ticks) == (
        "exit",
        (1, 2),
        (11, 12),
    )
    assert result.reopen(cite) == entry
    with pytest.raises(ValueError, match="unknown_transition"):
        result.reopen(cite.model_copy(update={"ticks": (11, 12)}))


def test_identical_omissions_hide_the_ranking():
    first, last = recording("first"), recording("last")
    partial = (clip(first, 0, 1, 2),)
    result = compare(cohort(first, last), partial, partial)
    assert result.coverage.baseline.missing == result.coverage.candidate.missing == 1
    assert result.status == "incomplete" and result.worst is None and not result.transitions


def test_incomplete_samples_cannot_be_ranked_as_equal_or_inapplicable():
    first = recording("first")
    left = (clip(first, 0, 1, 2),)
    result = compare(cohort(first), left, (clip(first, 0, 1),))
    assert result.coverage.status == "matched"
    assert result.status == "incomplete" and result.worst is None
    whole = recording("first", start=10, end=12)
    full = (clip(whole, 0, 1, 2),)
    result = compare(cohort(whole), full, full)
    assert result.status == "not_applicable" and result.worst is None


@pytest.mark.parametrize("change", ["duplicate", "absent", "rig", "clock", "source"])
def test_refuse_unrelated_or_ambiguous_motion(change):
    first = recording("first")
    left = clip(first, 0, 1, 2)
    courier, *others = left.lineup
    if change == "duplicate":
        others.append(courier)
    if change == "rig":
        courier = courier.model_copy(update={"rig": "arm"})
    if change == "clock":
        stream = courier.evaluation.model_copy(update={"timebase": motion["base"].timebase})
        courier = courier.model_copy(update={"evaluation": stream})
    right = left.model_copy(
        update={
            "lineup": tuple(others) if change == "absent" else (courier, *others),
            "source_id": "other" if change == "source" else left.source_id,
        }
    )
    with pytest.raises(ValueError, match=change):
        compare(cohort(first), (left,), (right,))


def test_reject_substituting_parent_for_original_and_changed_approval():
    first = recording("first")
    clips = (clip(first, 0, 1, 2),)
    plan = cohort(first)
    with pytest.raises(ValueError, match="original_changed"):
        compare(plan.model_copy(update={"original": "b" * 64}), clips, clips)
    stream = Appearance(**context, appearance="a" * 64, clips=clips)
    with pytest.raises(ValueError, match="plan_changed"):
        compare_character(plan, stream, stream, approved="f" * 64)


def test_actual_evaluator_and_clip_ids_both_matter():
    first = recording("first")
    clips = (clip(first, 0, 1, 2),)
    result = compare(cohort(first), clips, clips, evaluator_sha256="f" * 64)
    assert result.coverage.candidate.changed == ("evaluator_sha256",)
    assert result.worst is None
    with pytest.raises(ValueError, match="duplicate_recording"):
        compare(cohort(first), clips, clips * 2)
    with pytest.raises(ValueError, match="recording_plan_mismatch"):
        compare(cohort(first).model_copy(update={"motions": (first, first)}), clips, clips)


@pytest.mark.parametrize("change", ["clock", "joint", "character"])
def test_the_same_character_and_sampling_plan_apply_to_every_recording(change):
    first, last = recording("first"), recording("last")
    if change == "clock":
        last = recording("last", 22, 22).model_copy(update={"hz": 15})
    if change == "joint":
        last = last.model_copy(update={"joints": last.joints[:1]})
    if change == "character":
        hold = last.intervals[0]
        other = hold.profile.model_copy(update={"subject": "driver"})
        last = last.model_copy(
            update={"intervals": (hold.model_copy(update={"profile": other}),)}
        )
    clips = (clip(first, 0, 1, 2), clip(last, 0, 1, 2))
    with pytest.raises(ValueError, match=f"{change}_mismatch"):
        compare(cohort(first, last), clips, clips)


def test_missing_protected_point_withholds_an_otherwise_measurable_clip():
    first, last = recording("first"), recording("last")
    clips = (clip(first, 0, 1, 2), clip(last, 0, 1, 2))
    altered = clip(last, 0, 1, 2)
    altered.lineup[2].evaluation.poses[1].positions.clear()
    result = compare(cohort(first, last), clips, (clip(first, 0, 5, 2), altered))
    assert result.status == "incomplete" and result.worst is None


def test_reopened_citation_tracks_measurement_even_when_version_ids_stay_the_same():
    first = recording("first")
    plan = cohort(first)
    still = clip(first, 0, 0, 0)
    entry = compare(plan, (still,), (still,)).worst
    saved = type(entry.citation).model_validate_json(entry.citation.model_dump_json())
    reordered = still.model_copy(update={"lineup": still.lineup[::-1]})
    assert compare(plan, (still,), (reordered,)).reopen(saved) == entry

    changed = compare(plan, (still,), (clip(first, 0, 88, 0),))
    assert changed.worst.draft == 88
    with pytest.raises(ValueError, match="unknown_transition"):
        changed.reopen(saved)
