import json
from fractions import Fraction

import pytest

from kinelab.character_studio import inspect_draft
from kinelab.context import ReviewConnection


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from character_draft import courier
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "inputs")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    session = connection, pending, turn, pending.cite(connection, turn), courier(launch)
    draft = inspect_draft(*session, seconds=Fraction(5, 4), change=("lean", 1))["draft"]
    return session, json.dumps(draft).encode()


def test_follow_the_gap_into_the_reach_and_reopen_only_the_verified_detail(host):
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    expected = json.dumps({**json.loads(approved), "seconds": "4/3"})
    approved = json.dumps(
        {**json.loads(approved), "settings": {"width": 0, "lean": 1}}
    ).encode()
    review = CharacterReview(*session, approved, lambda: approved)
    summary = review.read(connection, pending, turn_ref=turn)
    assert summary["selection"] == {"seconds": "5/4", "sample": None, "bracket": [7, 8]}
    assert summary["cited_seconds"] == "4/3"
    assert summary["samples"] == [7, 8, 9]
    assert summary["largest_gap"]["gap"] == pytest.approx(0.148)
    ref = summary["draft_ref"]
    first = review.read(connection, pending, turn_ref=turn, draft_ref=ref, sample=7)
    assert all(j["draft_travel"] is j["reference_travel"] is None for j in first["joints"])
    detail = review.read(connection, pending, turn_ref=turn, draft_ref=ref, sample=8)
    assert detail["seconds"] == detail["cited_seconds"] == "4/3"
    assert detail["selection"] == summary["selection"]
    assert detail["held"] == ["lean"] and detail["reason"]
    head = next(j for j in detail["joints"] if j["name"] == "head")
    assert head["gap"] == 0 and head["draft_travel"] != head["reference_travel"]
    assert review.reopen(detail) == expected
    head["gap"] = False
    with pytest.raises(ValueError, match="draft_unavailable"):
        review.reopen(detail)


def test_another_draft_or_host_cannot_reuse_the_reference(host):
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    current = approved

    def load():
        if current is None:
            raise OSError("private")
        return current

    review = CharacterReview(*session, approved, load)
    summary = review.read(connection, pending, turn_ref=turn)
    args = {"turn_ref": turn, "draft_ref": summary["draft_ref"], "sample": 8}
    fresh = CharacterReview(*session, approved, load)
    assert fresh.read(connection, pending, **args)["status"] == "unavailable"
    assert (
        review.read(connection, pending, **(args | {"sample": 8.0}))["status"]
        == "invalid_request"
    )
    assert (
        review.read(connection, pending, **(args | {"path": "other"}))["status"]
        == "invalid_request"
    )
    current = json.dumps({**json.loads(approved), "settings": {"width": 1, "lean": 0}}).encode()
    assert review.read(connection, pending, **args)["status"] == "unavailable"
    current = None
    assert not review.available(connection, pending)
    assert review.read(connection, pending, **args)["status"] == "unavailable"


def test_changed_grant_during_final_file_read_discards_the_result(host):
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    revision = 0
    pending.grant_revision = lambda: revision

    reads = 0

    def load():
        nonlocal revision, reads
        reads += 1
        if reads == 2:
            revision = 1
        return approved

    review = CharacterReview(*session, approved, load)
    assert review.read(connection, pending, turn_ref=turn)["status"] == "unavailable"

    assert reads == 2


def test_revoked_session_does_not_open_material(host):
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    reads = []
    revision = 0
    pending.grant_revision = lambda: revision

    def load():
        reads.append(True)
        return approved

    review = CharacterReview(*session, approved, load)
    revision = None
    assert not review.available(connection, pending)
    assert review.read(connection, pending, turn_ref=turn)["status"] == "unavailable"
    assert not reads


def test_discovery_withholds_an_incompatible_draft(host):
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    other = json.dumps({**json.loads(approved), "profile_revision": "another"}).encode()
    review = CharacterReview(*session, other, lambda: other)
    assert not review.available(connection, pending)
    assert review.read(connection, pending, turn_ref=turn)["status"] == "unavailable"


def test_proposal_retry_and_follow_up_reuse_a_single_search(host, monkeypatch):
    import kinelab.character_variations as api
    from kinelab.character_review import CharacterReview

    session, approved = host
    connection, pending, turn, *_ = session
    review = CharacterReview(*session, approved, lambda: approved)
    first = review.read(connection, pending, turn_ref=turn)
    scope = {"turn_ref": turn, "draft_ref": first["draft_ref"]}
    reader = api.Variations(review)

    def ask(**args):
        return reader.read(connection, pending, **scope, **args)

    unsupported = ask(goal="promote")
    assert unsupported["status"] == "invalid_request"
    assert unsupported["goals"] == ["less_travel", "more_travel"]
    assert ask(goal="less_travel", path="draft")["status"] == "invalid_request"
    result = ask(goal="less_travel")
    assert result["status"] == "ready" and result["evaluations"] == 2
    ref = result["choices"][0]["proposal_ref"]
    reverse = ask(goal="more_travel")
    assert reverse["choices"][0]["value"] != result["choices"][0]["value"]
    assert reverse["choices"][0]["control"] != result["choices"][0]["control"]
    monkeypatch.setattr(api, "propose", lambda *_: pytest.fail("unexpected search"))
    assert ask(goal="less_travel") == result
    assert ask(proposal_ref=ref)["goal"] == "less_travel"
    other = api.Variations(review)
    assert other.read(connection, pending, **scope, proposal_ref=ref)["status"] == "unavailable"
    pending.grant_revision = lambda: 1
    assert ask(proposal_ref=ref)["status"] == "unavailable"
    assert ask(goal="less_travel")["status"] == "unavailable"
