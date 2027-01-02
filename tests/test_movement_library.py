import pytest

from kinelab.motion_reference import MotionReference
from kinelab.movement_library import MovementLibrary, Segment, Taxonomy
from kinelab.projects import ProjectSession


def open_library(session, selected, catalog, resolve=None, approved=None):
    def current(source, sequence):
        if (source, sequence) == ("clip", "one"):
            return segment(selected.project).start.model_copy(update={"frame": 0}), 60
        return None

    return MovementLibrary(
        session,
        selected,
        catalog,
        db=selected.root / "library.db",
        resolve=resolve or current,
        approved_catalog=approved or Taxonomy.model_validate(catalog).fingerprint,
    )


@pytest.fixture
def session(tmp_path):
    path = tmp_path / "projects.toml"
    path.write_text(
        'schema="projects-v1"\n'
        + "".join(
            f"""
[projects.{name}]
root="."
policy_version="v1"
operator="demo"
capabilities=["motion"]
[projects.{name}.extensions]
terminology={{segment="Interval"}}
rig="human-v1"
taxonomy="{name}-v1"
annotations="marks-v1"
providers=[]
metrics=[]
export="table-v1"
"""
            for name in ("dance", "rowing")
        )
    )
    return ProjectSession(path, operator="demo")


def select(session, project="dance"):
    return session.switch({"project": project, "capability": "motion"})


def inventory(project="dance"):
    return {
        "project": project,
        "version": project + "-v1",
        "entries": [{"code": "A", "label": "Slow turn"}, {"code": "B", "label": "Fast turn"}],
    }


def segment(project="dance", **changes):
    ref = MotionReference(
        project=project,
        skeleton="human-v1",
        revision="take-1",
        source_id="clip",
        sequence_id="one",
        timebase={"numerator": 1, "denominator": 30},
        units="m",
        frame=4,
        space="world",
    )
    return Segment(
        **(
            {
                "start": ref,
                "stop": 9,
                "taxonomy": project + "-v1",
                "annotations": "marks-v1",
                "code": "A",
            }
            | changes
        )
    )


@pytest.mark.parametrize("project", ["dance", "rowing"])
def test_review_and_correction(session, project):
    library = open_library(session, select(session, project), inventory(project))
    first = library.add("one", segment(project))
    rejected = library.add("two", segment(project))
    library.review(rejected, "rejected")
    assert library.dataset() == ()
    approved = library.review(first, "approved")
    assert library.dataset() == (approved,)
    assert approved.segment.start == segment(project).start
    corrected = library.correct(approved, segment(project, code="B", stop=12))
    assert library.dataset() == ()
    assert library.search("FAST") == (corrected,)
    assert library.search("A", status="rejected")[0].key == "two"
    assert library.history("one") == (first, approved, corrected)
    assert approved.segment.stop == 9
    with pytest.raises(ValueError):
        approved.segment.stop = 12
    with pytest.raises(ValueError):
        library.review(first, "approved")
    with pytest.raises(ValueError):
        library.add("one", segment(project))
    assert library.dataset() == ()
    latest = library.review(corrected, "approved")
    assert library.dataset() == (latest,)


@pytest.mark.parametrize(
    "changes",
    [
        {"taxonomy": "dance-v2"},
        {"annotations": "marks-v2"},
        {"code": "C"},
        {"stop": 4},
        {"start": segment("rowing").start},
    ],
)
def test_invalid_segment(session, changes):
    library = open_library(session, select(session), inventory())
    with pytest.raises(ValueError):
        library.add("bad", segment(**changes))
    assert library.search() == ()


def test_import_and_stale_selection(session):
    selected = select(session)
    for bad in [
        inventory("rowing"),
        inventory() | {"version": "dance-v2"},
        inventory() | {"entries": []},
        inventory() | {"entries": inventory()["entries"] * 2},
    ]:
        with pytest.raises(ValueError):
            open_library(session, selected, bad)
    library = open_library(session, selected, inventory())
    pending = library.add("one", segment())
    select(session, "rowing")
    for operation in [
        library.search,
        library.dataset,
        lambda: library.history("one"),
        lambda: library.review(pending, "approved"),
    ]:
        with pytest.raises(PermissionError):
            operation()


def test_csv_import(session):
    from kinelab.movement_library import import_taxonomy

    rows = 'Code,Family,Entry,Note\nA,Turns,"Slow, low",extra\n'
    taxonomy = import_taxonomy("dance", "dance-v1", rows)
    library = open_library(session, select(session), taxonomy)
    pending = library.add("one", segment())
    assert library.search("turns") == library.search("slow, low") == (pending,)
    assert library.dataset() == ()
    for malformed in [
        rows + "A,Other,Fast,x\n",
        rows + "B,Other\n",
        rows.replace("Note", "Code"),
        rows.replace("Turns", " "),
    ]:
        with pytest.raises(ValueError):
            import_taxonomy("dance", "dance-v1", malformed)


def test_reopen(session):
    selected = select(session)
    first = open_library(session, selected, inventory())
    pending = first.add("one", segment())
    second = open_library(session, selected, inventory())
    assert second.history("one") == (pending,)
    approved = second.review(pending, "approved")
    with pytest.raises(ValueError):
        first.correct(pending, segment(code="B"))
    assert first.dataset() == (approved,)


def test_catalog_drift(session):
    selected = select(session)
    open_library(session, selected, inventory()).add("one", segment())
    changed = inventory()
    changed["entries"][0]["label"] = "Different"
    with pytest.raises(ValueError):
        open_library(session, selected, changed)


def test_unknown_sequence(session):
    library = open_library(session, select(session), inventory())
    with pytest.raises(ValueError):
        library.add(
            "one", segment(start=segment().start.model_copy(update={"sequence_id": "absent"}))
        )
    with pytest.raises(ValueError):
        library.add("two", segment(stop=61))


def test_host_pin_and_scope(session, tmp_path):
    selected = select(session)
    with pytest.raises(ValueError):
        open_library(session, selected, inventory(), approved="0" * 64)
    library = open_library(session, selected, inventory())
    old = library.add("one", segment())
    assert old.catalog == Taxonomy.model_validate(inventory()).fingerprint
    assert old.revision_id == library.history("one")[0].revision_id
    assert open_library(session, select(session, "rowing"), inventory("rowing")).search() == ()
    registry = tmp_path / "projects.toml"
    registry.write_text(registry.read_text().replace('operator="demo"', 'operator="other"'))
    other = ProjectSession(registry, operator="other")
    isolated = open_library(other, select(other), inventory())
    assert isolated.search() == ()
    with pytest.raises(ValueError):
        isolated.review(old, "approved")


def test_film_to_dataset(session):
    from fractions import Fraction

    from kinelab.event_list import DisplayedSample, EventList, WindowRef
    from kinelab.film_review import Film, FilmReview
    from kinelab.movement_library import film_timeline

    film = Film(
        play_id="clip",
        title="Turn",
        description="Solo",
        finding="Sample",
        frames=60,
        fps=Fraction(30),
        evidence_revision="a" * 64,
        source_sha256="b" * 64,
        events=EventList(
            window=WindowRef(
                project="dance", recording_id="clip", revision="r1", interval_id="one"
            ),
            source_timebase=segment().start.timebase,
            samples=(
                DisplayedSample(displayed_sample=15, seconds=Fraction(1, 2), source_tick=15),
            ),
        ),
    )
    films = {"clip": film}
    reader = FilmReview(films.get, project="dance")

    def resolve(source, sequence):
        return film_timeline(
            reader, source, sequence, skeleton="human-v1", units="m", space="world"
        )

    origin, frames = resolve("clip", "one")
    assert origin.revision == film.review_ref and frames == 60
    assert resolve("clip", "missing") is None
    library = open_library(session, select(session), inventory(), resolve)
    pending = library.add("one", segment(start=origin, stop=60))
    films.clear()
    with pytest.raises(ValueError):
        library.review(pending, "approved")
    films["clip"] = film
    approved = library.review(pending, "approved")
    assert library.dataset() == (approved,)
    films["clip"] = film.model_copy(update={"source_sha256": "d" * 64})
    with pytest.raises(ValueError):
        library.dataset()
    assert library.history("one") == (pending, approved)


def test_shorter_source(session):
    origin = segment().start.model_copy(update={"frame": 0})
    frames = 10
    library = open_library(session, select(session), inventory(), lambda *_: (origin, frames))
    pending = library.add("one", segment())
    frames = 8
    with pytest.raises(ValueError):
        library.review(pending, "approved")
    frames = 9
    library.review(pending, "approved")
    frames = 8
    with pytest.raises(ValueError):
        library.dataset()


def test_correction_during_selection(session):
    selected = select(session)
    writer = open_library(session, selected, inventory())
    approved = writer.review(writer.add("one", segment()), "approved")

    def resolve(source, sequence):
        writer.correct(approved, segment(code="B"))
        return segment().start.model_copy(update={"frame": 0}), 60

    reader = open_library(session, selected, inventory(), resolve)
    with pytest.raises(ValueError, match="stale_revision"):
        reader.dataset()
    assert reader.dataset() == ()


@pytest.mark.parametrize(
    "bad",
    [
        {"frame": -1},
        {"frame": False},
        {"timebase": segment().start.timebase.model_copy(update={"numerator": True})},
    ],
)
def test_invalid_copy_cannot_poison_history(session, bad):
    selected = select(session)
    library = open_library(session, selected, inventory())
    good = library.review(library.add("good", segment()), "approved")
    corrupted = segment().model_copy(update={"start": segment().start.model_copy(update=bad)})
    with pytest.raises(ValueError):
        library.add("bad", corrupted)
    with pytest.raises(ValueError):
        library.correct(good, corrupted)
    assert library.dataset() == (good,)
    reopened = open_library(session, selected, inventory())
    assert reopened.history("bad") == ()
    assert reopened.dataset() == (good,)


def test_distinct_subjects_and_whole_sequence(session):
    selected = select(session)
    actors = {"left", "right"}

    def subjects(ref, stop):
        assert ref == segment().start and stop == 9
        return frozenset(actors)

    library = MovementLibrary(
        session,
        selected,
        inventory(),
        db=selected.root / "library.db",
        approved_catalog=Taxonomy.model_validate(inventory()).fingerprint,
        resolve=lambda *_: (segment().start.model_copy(update={"frame": 0}), 60),
        resolve_subjects=subjects,
    )
    whole = library.review(library.add("all", segment()), "approved")
    left = library.add("one", segment(subject_id="left"))
    right = library.add("two", segment(subject_id="right"))
    with pytest.raises(ValueError):
        library.add("unknown", segment(subject_id="unknown"))
    actors.remove("left")
    with pytest.raises(ValueError):
        library.review(left, "approved")
    actors.add("left")
    one = library.review(left, "approved")
    two = library.review(right, "approved")
    assert library.dataset() == (whole,)
    assert library.dataset(subject_id="left") == (one,)
    assert library.dataset(subject_id="right") == (two,)
    actors.remove("left")
    with pytest.raises(ValueError):
        library.dataset(subject_id="left")
    assert library.dataset(subject_id="right") == (two,)
    assert library.dataset() == (whole,)
    reopened = open_library(session, selected, inventory())
    with pytest.raises(ValueError):
        reopened.dataset(subject_id="right")
