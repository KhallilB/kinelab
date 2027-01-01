from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.character_decisions import CharacterDecisions

helpers = run_path("src/kinelab/test_character_cohort.py")


def comparison():
    first = helpers["recording"]("first")
    last = helpers["recording"]("last", 21, 21).model_copy(update={"lead_in": 20})

    def pair(x):
        a = helpers["clip"](first, 0, x, 2)
        b = helpers["clip"](last, 0, x * 2, 8)

        def shifted(actor):
            stream = actor.evaluation
            poses = tuple(p.model_copy(update={"tick": p.tick + 10}) for p in stream.poses)
            return actor.model_copy(
                update={"evaluation": stream.model_copy(update={"poses": poses})}
            )

        return a, b.model_copy(update={"lineup": tuple(map(shifted, b.lineup))})

    return helpers["compare"](helpers["cohort"](first, last), pair(1), pair(3))


@pytest.fixture
def book(tmp_path):
    result = comparison()
    return CharacterDecisions(tmp_path, "demo", "one", lambda: result, lambda: 7)


def test_stale_second_writer_retains_note_and_retries_against_new_head(book):
    other = replace(book, reviewer="two")
    first, _, second, _ = book.source().transitions
    keep = book.prepare(first, choice="Keep", note="Clear contact")
    pending = other.prepare(second, choice="Revise", note="Check timing")
    saved = book.save(keep)
    with pytest.raises(ValueError, match="stale_decision"):
        other.save(pending)
    assert other.history() == (saved,)
    assert pending.note == "Check timing"
    updated = other.save(other.prepare(second, choice=pending.choice, note=pending.note))
    assert updated.previous == saved.reference
    assert book.save(keep) == saved
    assert book.history() == (saved, updated)
    reopened = replace(book)
    earlier, later = (reopened.reopen(r.reference) for r in (saved, updated))
    assert earlier.transition.citation.samples == later.transition.citation.samples == (0, 1)
    assert earlier.transition.citation.ticks == (10, 11)
    assert later.transition.citation.ticks == (20, 21)
    assert (later.transition.original, later.transition.draft) == (2, 6)
    assert later.original == earlier.original == "a" * 64
    assert later.reviewer == "two"


def test_one_publication_wins_and_lost_ack_can_be_retried(book, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from kinelab import character_decisions

    pending = [
        book.prepare(book.source().worst, choice=c, note="At the stop")
        for c in ("Revise", "Discard")
    ]
    gate = Barrier(2)
    publish = character_decisions._publish

    def together(*args, **kwargs):
        gate.wait(timeout=5)
        publish(*args, **kwargs)

    def attempt(item):
        try:
            return book.save(item)
        except ValueError as exc:
            assert str(exc) == "stale_decision"
            return None

    monkeypatch.setattr(character_decisions, "_publish", together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, pending))
    assert results.count(None) == 1
    (winner,) = book.history()
    assert book.save(winner) == winner
    assert book.history() == (winner,)


@pytest.mark.parametrize("change", ["permission", "source", "reviewer", "measurement"])
def test_refuse_changed_decision_before_publication(book, change):
    pending = book.prepare(book.source().worst, choice="Discard", note="Check again")
    if change == "permission":
        book = replace(book, revision=lambda: 8)
    elif change == "source":
        original = book.source()
        book = replace(book, source=lambda: original.model_copy(update={"original": "f" * 64}))
    elif change == "reviewer":
        book = replace(book, reviewer="other")
    else:
        pending = pending.model_copy(
            update={"transition": pending.transition.model_copy(update={"draft": 90.0})}
        )
    with pytest.raises(ValueError, match="decision_unavailable"):
        book.save(pending)
    assert not list(book.root.rglob("*.json"))


@pytest.mark.parametrize("change", ["grant", "regrant", "source", "revision", "tamper"])
def test_share_rechecks_evidence_and_permission_during_read(book, change):
    original = book.source()
    state = {"share": 2, "revision": 7, "source": original}
    active = False

    def source():
        if active and change == "revision":
            state["revision"] += 1
        if active and change == "regrant":
            state["share"] += 1
        return state["source"]

    book = replace(book, source=source, revision=lambda: state["revision"])
    saved = book.save(book.prepare(original.transitions[2], choice="Keep", note="Clean"))
    read = book.share(saved.reference, lambda: state["share"])
    assert read() == (saved, (original.transitions[3],))
    active = True
    if change == "grant":
        state["share"] = None
    elif change == "source":
        state["source"] = original.model_copy(update={"transitions": original.transitions[:2]})
    elif change == "tamper":
        path = next(book.root.rglob("*.json"))
        path.write_bytes(path.read_bytes().replace(b"Clean", b"Other"))
    with pytest.raises(ValueError, match="decision_unavailable"):
        read()


@pytest.mark.parametrize("note", ["", "   ", "x" * 241, "a\nb"])
def test_note_is_short_and_displayable(book, note):
    with pytest.raises(ValueError, match="invalid_decision"):
        book.prepare(book.source().worst, choice="Keep", note=note)


def test_changed_source_cannot_extend_or_hide_existing_history(book):
    saved = book.save(book.prepare(book.source().worst, choice="Keep", note="Clear"))
    changed = book.source().model_copy(update={"original": "f" * 64})
    other = replace(book, source=lambda: changed)
    with pytest.raises(ValueError, match="decision_unavailable"):
        other.save(other.prepare(changed.worst, choice="Revise", note="Try again"))
    assert book.history() == (saved,)


def test_retry_after_publication_lost_reply_reopens_one_record(book, monkeypatch):
    from kinelab import character_decisions

    pending = book.prepare(book.source().worst, choice="Discard", note="Try again")
    publish = character_decisions._publish

    def interrupted(*args, **kwargs):
        publish(*args, **kwargs)
        raise OSError("reply lost")

    with monkeypatch.context() as patch:
        patch.setattr(character_decisions, "_publish", interrupted)
        with pytest.raises(ValueError, match="decision_unavailable"):
            book.save(pending)
    reopened = replace(book)
    assert reopened.save(pending) == pending
    assert reopened.history() == (pending,)


def test_another_reviewer_cannot_share_the_authors_note(book):
    saved = book.save(book.prepare(book.source().worst, choice="Keep", note="Private"))
    other = replace(book, reviewer="two")
    with pytest.raises(ValueError, match="decision_unavailable"):
        other.share(saved.reference, lambda: 1)


@pytest.mark.parametrize(
    "change",
    [
        {"point": "tip"},
        {"samples": (4, 5), "ticks": (14, 15)},
        {"samples": (4, 5)},
        {"ticks": (14, 15)},
        {"source_id": "other"},
        {"recording_id": "other"},
        {"measurement": "f" * 64},
        {"plan": "f" * 64},
        {"draft": "f" * 64},
    ],
)
def test_shared_neighbors_exclude_gaps_and_unrelated_measurements(book, change):
    source = book.source()
    first, second, *_ = source.transitions
    unrelated = second.model_copy(
        update={"citation": second.citation.model_copy(update=change)}
    )
    changed = source.model_copy(update={"transitions": (first, unrelated)})
    book = replace(book, source=lambda: changed)
    saved = book.save(book.prepare(first, choice="Keep", note="Entry"))
    assert book.share(saved.reference, lambda: 1)() == (saved, ())


def test_shared_neighbor_is_adjacent_in_time_even_with_other_points_between(book):
    source = book.source()
    first, second, *_ = source.transitions
    tip = first.model_copy(
        update={"citation": first.citation.model_copy(update={"point": "tip"})}
    )
    changed = source.model_copy(update={"transitions": (first, tip, second)})
    book = replace(book, source=lambda: changed)
    saved = book.save(book.prepare(second, choice="Revise", note="Exit"))
    assert book.share(saved.reference, lambda: 1)() == (saved, (first,))
