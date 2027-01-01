from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.character_cohort import compare_character
from kinelab.character_decisions import CharacterDecisions
from kinelab.profile_proposals import propose

fixtures = run_path("src/kinelab/test_profile_proposals.py")


def book_for(root, context, scope="first"):
    def source():
        return compare_character(
            context.plan, context.original, context.parent, approved=context.plan.fingerprint
        )

    return CharacterDecisions(root, scope, "owner", source, lambda: 7)


def decide(book, choice):
    pending = book.prepare(book.source().worst, choice=choice, note="Compare this reach")
    return book.save(pending)


def library(*items):
    from kinelab.character_library import CharacterLibrary, ReviewedVersion

    versions = tuple(ReviewedVersion(book, ctx, head.reference) for book, ctx, head in items)
    profile = versions[0].context.plan.motions[0].intervals[0].profile
    return CharacterLibrary(profile.project, profile.subject, "a" * 64, "owner", versions)


def test_discard_supersedes_an_earlier_shared_keep_across_rebuilds(tmp_path):
    first = fixtures["context"]()
    second = replace(first, parent=first.parent.model_copy(update={"appearance": "c" * 64}))
    one, two = book_for(tmp_path, first), book_for(tmp_path, second, "second")
    previous = decide(one, "Keep")
    shared = one.share(previous.reference, lambda: 1)
    other = decide(two, "Keep")
    before = library((one, first, previous), (two, second, other))
    assert before.kept() == (previous, other)
    revisit = decide(one, "Keep")
    discarded = decide(one, "Discard")
    latest = decide(replace(one, reviewer="guest"), "Keep")
    after = library((one, first, latest), (two, second, other))
    assert after.kept() == (other,)
    with pytest.raises(ValueError, match="version_unavailable"):
        after.shared(shared)
    with pytest.raises(ValueError, match="version_unavailable"):
        before.kept()
    assert replace(after).verify_history(after.export_history()) == (
        previous,
        revisit,
        discarded,
        latest,
        other,
    )


def arm_context():
    source = fixtures["context"]()
    motion = fixtures["fixture"]["motion"]
    plan = motion["plan"](3, motion["protect"]("reach", 11, 11))
    profile = plan.intervals[0].profile
    from kinelab.character_cohort import Actor, Clip

    def evaluate(plan, settings):
        x = settings["style"]
        poses = motion["evaluate"](plan, [(x, 0, 0), (2, 0, 0), (4 + settings["width"], 0, 0)])
        return Clip(
            source_id=profile.source_id,
            recording_id=profile.recording_id,
            lineup=(Actor(character=profile.subject, rig="arm", evaluation=poses),),
        )

    baseline = evaluate(plan, {"style": 0, "width": 1})
    draft = evaluate(plan, source.settings)
    return replace(
        source,
        plan=fixtures["fixture"]["cohort"](plan),
        original=source.original.model_copy(update={"clips": (baseline,)}),
        parent=source.parent.model_copy(update={"clips": (draft,)}),
        evaluate=evaluate,
    )


@pytest.mark.parametrize("make", [fixtures["context"], arm_context])
def test_preview_from_only_the_latest_exact_share(tmp_path, make):
    ctx = make()
    book = book_for(tmp_path, ctx)
    old = decide(book, "Keep")
    new = decide(book, "Keep")
    lib = library((book, ctx, new))
    permission = 1
    shared = book.share(new.reference, lambda: permission)
    assert lib.shared(shared) == new
    request = lib.shared_request(shared, "next", "less_travel")
    assert request == lib.request(new.reference, "next", "less_travel")
    assert request.project == lib.project and request.subject == lib.character
    assert request.original == "a" * 64 and request.parent == "b" * 64
    assert request.settings == ctx.settings and request.parent_revision == ctx.parent_revision
    reply = propose(ctx, request)
    assert reply.parent == book.source() and reply.candidates
    assert all(c.evidence.original == request.original for c in reply.candidates)
    with pytest.raises(ValueError, match="version_unavailable"):
        lib.shared(book.share(old.reference, lambda: 1))
    permission += 1
    with pytest.raises(ValueError, match="version_unavailable"):
        lib.shared_request(shared, "again", "less_travel")
    assert book.history() == (old, new)


def test_untrusted_import_cannot_replace_the_live_history(tmp_path):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    discard = decide(book, "Discard")
    lib = library((book, ctx, discard))
    records = lib.export_history()
    divergent = discard.model_copy(update={"choice": "Keep"}).model_dump_json().encode()
    for incoming in (records[:1], (records[0], divergent), records[::-1]):
        with pytest.raises(ValueError, match="version_unavailable"):
            lib.verify_history(incoming)
    for changed in (replace(lib, project="elsewhere"), replace(lib, reviewer="guest")):
        with pytest.raises(ValueError, match="version_unavailable"):
            changed.verify_history(records)
    assert book.history() == (keep, discard)
    assert lib.kept() == ()


def test_offline_copy_must_match_the_pinned_head_and_current_source(tmp_path):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    discard = decide(book, "Discard")
    for other in ("Keep", None):
        copy = replace(book, root=tmp_path / str(other))
        copy.root.mkdir()
        assert copy.save(keep) == keep
        if other:
            decide(copy, other)
        with pytest.raises(ValueError, match="version_unavailable"):
            library((copy, ctx, discard)).kept()
    changed = replace(ctx, parent=ctx.parent.model_copy(update={"clips": ctx.original.clips}))
    with pytest.raises(ValueError, match="version_unavailable"):
        library((book, changed, discard)).kept()
    with pytest.raises(ValueError, match="version_unavailable"):
        library((book, ctx, discard), (book, ctx, discard)).kept()


def test_discard_while_reopening_a_shared_comparison_withholds_it(tmp_path):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    share = book.share(keep.reference, lambda: 1)

    def source():
        decide(book, "Discard")
        return book.source()

    lib = library((replace(book, source=source), ctx, keep))
    with pytest.raises(ValueError, match="version_unavailable"):
        lib.shared(share)


def test_settings_cannot_drift_after_approval(tmp_path):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    lib = library((book, ctx, keep))
    ctx.settings["style"] = 1
    with pytest.raises(ValueError, match="version_unavailable"):
        lib.request(keep.reference, "next", "less_travel")


def test_share_revoked_during_final_library_permission_check(tmp_path):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    permission = 1
    shared = book.share(keep.reference, lambda: permission)
    opened = False

    def source():
        nonlocal opened
        opened = True
        return book.source()

    def revision():
        nonlocal permission
        if opened:
            permission = None
        return 7

    session = replace(book, source=source, revision=revision)
    with pytest.raises(ValueError, match="version_unavailable"):
        library((session, ctx, keep)).shared(shared)


@pytest.mark.parametrize("during", ["library", "share"])
def test_discard_during_final_permission_check_withholds_keep(tmp_path, during):
    ctx = fixtures["context"]()
    book = book_for(tmp_path, ctx)
    keep = decide(book, "Keep")
    exiting = False
    checks = 0

    def revision():
        nonlocal checks, exiting
        checks += 1
        if checks == 2:
            exiting = True
            if during == "library":
                decide(book, "Discard")
        return 7

    def permission():
        if exiting and during == "share":
            decide(book, "Discard")
        return 1

    shared = book.share(keep.reference, permission)
    lib = library((replace(book, revision=revision), ctx, keep))
    with pytest.raises(ValueError, match="version_unavailable"):
        lib.shared(shared)
    assert book.history()[-1].choice == "Discard"


def test_discard_while_listing_another_version_removes_only_the_superseded_row(tmp_path):
    from types import SimpleNamespace

    from kinelab.character_variations import KeptVersion, current_versions

    ctx = fixtures["context"]()
    first = book_for(tmp_path, ctx)
    other = replace(ctx, parent=ctx.parent.model_copy(update={"appearance": "c" * 64}))
    second = book_for(tmp_path, other, "second")
    one, two = decide(first, "Keep"), decide(second, "Keep")

    def withdraw(*_):
        decide(first, "Discard")
        return True

    def entry(book, context, item, authorize):
        review = SimpleNamespace(_ref=book.scope, _turn="now", _authorized=authorize)
        grant = book.share(item.reference, lambda: 1)
        return KeptVersion(review, library((book, context, item)), grant, False)

    versions = entry(first, ctx, one, lambda *_: True), entry(second, other, two, withdraw)
    rows = current_versions(versions, None, None, "now")
    assert [row["draft_ref"] for row in rows] == ["second"]
    assert not rows[0]["can_compare"]
