from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.character_cohort import Appearance
from kinelab.profile_proposals import ProposalContext, propose, request_proposals, verify_reply

fixture = run_path("src/kinelab/test_character_cohort.py")
clip = fixture["clip"]


def evaluate(motion, settings):
    return clip(motion, settings["style"], 2, 4 + settings["width"])


def context():
    motions = tuple(fixture["recording"](name) for name in ("first", "last"))
    original = Appearance(
        **fixture["context"],
        appearance="a" * 64,
        clips=tuple(clip(m, 0, 2, 3) for m in motions),
    )
    parent = original.model_copy(
        update={
            "appearance": "b" * 64,
            "parent": original.appearance,
            "clips": tuple(clip(m, 0, 2, 4) for m in motions),
        }
    )
    return ProposalContext(
        plan=fixture["cohort"](*motions),
        original=original,
        parent=parent,
        settings={"style": 0, "width": 0},
        parent_revision="v1",
        grant="grant-1",
        evaluate=evaluate,
    )


def test_parent_revision_change_invalidates_otherwise_plausible_reply():
    host = context()
    request = request_proposals(host, "ask-1", "less_travel")
    previous = propose(host, request)
    reply = previous.model_dump(mode="json")
    changed = replace(host, parent_revision="v2")
    with pytest.raises(ValueError, match="stale_request"):
        verify_reply(changed, request, reply)
    assert previous.status == "ranked" and previous.model_dump(mode="json") == reply


@pytest.mark.parametrize("goal,travels", [("less_travel", [6, 10]), ("more_travel", [10, 6])])
def test_replay_across_cast_slots_preserves_each_source_and_rank(goal, travels):
    host = context()
    request = request_proposals(host, "ask-1", goal)
    result = propose(host, request)
    assert result.evaluations == 4 and result.unit == "cm" and result.unknowns
    assert [c.travel for c in result.candidates] == travels
    assert len({c.ref for c in result.candidates}) == 2
    for candidate in result.candidates:
        assert candidate.settings == {**host.settings, candidate.control: 1}
        assert candidate.evidence.parent == host.parent.appearance
        direction = "less" if candidate.travel == 6 else "more"
        assert f"2 cm {direction} than the parent" in candidate.reason
        assert [t.citation.source_id for t in candidate.evidence.transitions] == [
            "source-first",
            "source-first",
            "source-last",
            "source-last",
        ]
    last = result.parent.transitions[-1]
    assert (last.original, last.draft, last.unit) == (1, 2, "cm")
    replayed = type(request).model_validate_json(request.model_dump_json())
    verified = verify_reply(host, replayed, result.model_dump(mode="json"))
    assert verified.model_dump_json() == result.model_dump_json()


def test_equal_scores_sort_by_control_then_value():
    host = replace(
        context(),
        evaluate=lambda motion, _: clip(motion, 0, 2, 4),
        settings={"width": 0, "style": 0.5},
    )
    result = propose(host, request_proposals(host, "ask-1", "more_travel"))
    assert all("same as the parent" in item.reason for item in result.candidates)
    assert [(c.control, c.value) for c in result.candidates] == [
        ("style", 0),
        ("style", 1),
        ("width", 1),
    ]


def test_one_missing_exit_withholds_the_entire_ranking():
    def missing(motion, settings):
        if settings["width"] and motion.intervals[0].profile.recording_id == "last":
            return clip(motion, 0, 2)
        return evaluate(motion, settings)

    host = replace(context(), evaluate=missing)
    reply = propose(host, request_proposals(host, "ask-1", "less_travel"))
    assert reply.status == "incomplete" and not reply.candidates


@pytest.mark.parametrize("limits", [{"max_candidates": 1}, {"max_evaluations": 3}])
def test_do_not_start_a_search_that_exceeds_either_budget(limits):
    host = replace(context(), evaluate=lambda *_: pytest.fail("over budget"))
    with pytest.raises(ValueError, match="budget_exceeded"):
        propose(host, request_proposals(host, "ask-1", "less_travel", **limits))


def test_protected_motion_must_match_the_original():
    host = replace(context(), evaluate=lambda motion, _: clip(motion, 0, 3, 4))
    with pytest.raises(ValueError, match="protected_joint_changed"):
        propose(host, request_proposals(host, "ask-1", "less_travel"))


def test_reject_edited_measurement_unknown_action_or_substituted_request():
    host = context()
    request = request_proposals(host, "ask-1", "less_travel")
    result = propose(host, request)
    reply = result.model_dump(mode="json")
    with pytest.raises(ValueError, match="invalid_reply"):
        verify_reply(host, request, {**reply, "promote": True})
    with pytest.raises(ValueError, match="invalid_reply"):
        verify_reply(host, request.model_copy(update={"request_id": "ask-2"}), reply)
    reply["candidates"][0]["evidence"]["transitions"][0]["draft"] = True
    with pytest.raises(ValueError, match="invalid_reply"):
        verify_reply(host, request, reply)


@pytest.mark.parametrize(
    "changes",
    [
        {"grant": "grant-2"},
        {"project": "other"},
        {"subject": "driver"},
        {"windows": ("first",)},
        {"plan": "e" * 64},
        {"original": "c" * 64},
        {"parent": "c" * 64},
        {"settings": {"style": 1, "width": 0}},
        {"limits": {"style": (0, 2), "width": (0, 1)}},
    ],
)
def test_stale_scope_cannot_start_an_evaluation(changes):
    host = replace(context(), evaluate=lambda *_: pytest.fail("stale scope"))
    request = request_proposals(host, "ask-1", "less_travel")
    with pytest.raises(ValueError, match="stale_request"):
        propose(host, request.model_copy(update=changes))


def test_a_second_interval_without_an_entry_withholds_all_ranks():
    host = context()
    first, last = host.plan.motions
    other = fixture["motion"]["protect"]("early", 10, 10, rig="figure")
    source = first.intervals[0].profile
    profile = other.profile.model_copy(
        update={
            "source_id": source.source_id,
            "recording_id": source.recording_id,
            "subject": source.subject,
        }
    )
    first = first.model_copy(
        update={"intervals": (*first.intervals, other.model_copy(update={"profile": profile}))}
    )

    def replace_first(appearance, xs):
        return appearance.model_copy(update={"clips": (clip(first, *xs), appearance.clips[1])})

    changed = replace(
        host,
        plan=fixture["cohort"](first, last),
        original=replace_first(host.original, (0, 2, 3)),
        parent=replace_first(host.parent, (0, 2, 4)),
        evaluate=lambda *_: pytest.fail("missing entry"),
    )
    result = propose(changed, request_proposals(changed, "ask-1", "more_travel"))
    assert result.status == "incomplete" and not result.candidates


def test_lost_acknowledgment_reuses_the_accepted_preview(tmp_path, monkeypatch):
    from kinelab import profile_proposals as proposals
    from kinelab.publication import PublicationError

    host = context()
    request = request_proposals(host, "ask-1", "less_travel")
    reply = propose(host, request).model_dump(mode="json")
    publish = proposals._publish

    def lost(*args, **kwargs):
        publish(*args, **kwargs)
        raise PublicationError("publication_unconfirmed")

    monkeypatch.setattr(proposals, "_publish", lost)
    with pytest.raises(PublicationError, match="publication_unconfirmed"):
        proposals.save_preview(tmp_path, lambda: host, request, reply)
    (only,) = tmp_path.iterdir()
    before = only.read_bytes()
    host = replace(host, evaluate=lambda *_: pytest.fail("repeated evaluation"))
    first = proposals.save_preview(tmp_path, lambda: host, request, reply)
    assert first == proposals.save_preview(tmp_path, lambda: host, request, reply)
    assert list(tmp_path.iterdir()) == [only]
    with pytest.raises(ValueError):
        proposals.save_preview(tmp_path, lambda: host, request, {**reply, "promote": True})
    changed = replace(host, grant="withdrawn")
    with pytest.raises(ValueError, match="stale_request"):
        proposals.save_preview(tmp_path, lambda: changed, request, reply)
    assert only.read_bytes() == before
    only.write_bytes(before[:-1])
    with pytest.raises(ValueError):
        proposals.save_preview(tmp_path, lambda: host, request, reply)
    assert only.read_bytes() == before[:-1]


def test_recheck_the_parent_after_verification_before_any_write(tmp_path):
    from kinelab.profile_proposals import save_preview

    host = context()
    request = request_proposals(host, "ask-1", "less_travel")
    reply = propose(host, request).model_dump(mode="json")

    def changed(motion, settings):
        nonlocal host
        host = replace(host, parent_revision="v3")
        return evaluate(motion, settings)

    host = replace(host, evaluate=changed)
    with pytest.raises(ValueError, match="stale_request"):
        save_preview(tmp_path, lambda: host, request, reply)
    assert not list(tmp_path.iterdir())


def test_incomplete_comparison_cannot_be_accepted(tmp_path):
    from kinelab.profile_proposals import save_preview

    host = replace(context(), evaluate=lambda m, _: clip(m, 0, 2))
    request = request_proposals(host, "ask-1", "less_travel")
    reply = propose(host, request).model_dump(mode="json")
    with pytest.raises(ValueError, match="incomplete"):
        save_preview(tmp_path, lambda: host, request, reply)
    assert not list(tmp_path.iterdir())
