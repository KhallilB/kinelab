from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from math import tanh

import pytest

from kinelab.media import Decoded, JointAdapter, Media
from kinelab.motion_reference import MotionReference
from kinelab.observed_motion import Timebase
from kinelab.pose_tracking import Detection, Track
from kinelab.projects import ProjectSession, ProviderGrant
from kinelab.reconstruction import Approval, MotionHost, Reconstruction


def media(n=16):
    return Media(
        reference=MotionReference(
            project="demo",
            source_id="clip",
            sequence_id="take",
            revision="r1",
            skeleton=f"rig-{n}-v1",
            frame=3,
            units="m",
            space="z-up",
            timebase=Timebase(numerator=1001, denominator=30000),
        ),
        source_sha256=sha256(b"clip").hexdigest(),
        frames=4,
        joints=tuple(f"point{i}" for i in reversed(range(n))),
    )


def track(source, data):
    assert data.actor == "actor"
    return Track(
        media=source,
        provider="detector-v1",
        actor="actor",
        points=(Detection(xy=(1, 2), confidence=0.0),) + (None,) * (len(source.joints) - 1),
    )


def solve(observed):
    return Reconstruction(
        track=observed,
        provider="solver-v1",
        positions=((1, 2, 3),) + (None,) * (len(observed.points) - 1),
    )


@pytest.fixture
def host(tmp_path):
    registry = tmp_path / "registry.toml"
    (tmp_path / "demo").mkdir()
    registry.write_text("""schema="projects-v1"
[projects.demo]
root="demo"
policy_version="v1"
operator="demo"
capabilities=["motion"]
[projects.demo.extensions]
terminology={segment="Step"}
rig="rig-16-v1"
taxonomy="demo-v1"
annotations="marks-v1"
providers=["decode-v1","detector-v1","solver-v1","solver-v2"]
metrics=["distance-v1"]
export="table-v1"
""")
    session = ProjectSession(registry, operator="demo")
    selected = session.switch({"project": "demo", "capability": "motion"})
    source = media()
    order = tuple(f"point{i}" for i in range(23))
    clip = Decoded(
        reference=media(23).reference.model_copy(update={"space": "y-up"}),
        actor="actor",
        joints=order,
        frames=tuple(tuple((i, j, 2) for i in range(23)) for j in range(4)),
    )
    data = clip.model_dump_json().encode()
    adapter = JointAdapter(
        source_space="y-up",
        target_space="z-up",
        source_rig="rig-23-v1",
        source_order=order,
        target_rig="rig-16-v1",
        target_order=source.joints,
    )
    grant = ProviderGrant(selected, frozenset(selected.extensions.providers))
    live = [
        Approval(
            grant,
            source.model_copy(update={"source_sha256": sha256(data).hexdigest()}),
            "actor",
            "decode-v1",
            adapter,
            "detector-v1",
            track,
            "solver-v1",
            solve,
        )
    ]
    return MotionHost(session, selected, lambda: live[0]), live, data, session


def test_map_and_swap(host):
    pipeline, live, data, _ = host
    approved = live[0]
    decoded = approved.decode(data)
    assert decoded.frames[3] == tuple((i, -2, 3) for i in reversed(range(16)))
    assert approved.media.seconds == Fraction(3003, 30000)
    result = pipeline.reconstruct(data)
    assert result.pose.tick == 3 and result.pose.positions == {"point15": (1, 2, 3)}
    assert result.track.points[0].confidence == 0 and result.track.points[1] is None
    live[0] = replace(
        approved,
        solver_id="solver-v2",
        solve=lambda t: solve(t).model_copy(
            update={"provider": "solver-v2", "positions": ((1, 2, 3),) * 16}
        ),
    )
    other = pipeline.reconstruct(data)
    assert other.provider != result.provider and other.pose == result.pose
    assert len(media(8).joints) == 8


def test_last_survives_failure(host):
    pipeline, live, data, _ = host
    changes = {}
    live[0] = replace(live[0], solve=lambda t: solve(t).model_copy(update=changes))
    saved = pipeline.reconstruct(data)
    with pytest.raises(ValueError, match="source"):
        pipeline.reconstruct(b"changed")
    for update in (
        {"positions": ()},
        {"positions": ((float("nan"), 2, 3),) * 16},
        {"provider": "solver-v2"},
        {"track": saved.track.model_copy(update={"actor": "other"})},
    ):
        changes.clear()
        changes.update(update)
        with pytest.raises(ValueError):
            pipeline.reconstruct(data)
        assert pipeline.last is saved


@pytest.mark.parametrize(
    "change", ["actor", "provider", "points", "confidence", "missing", "media"]
)
def test_wrong_track(host, change):
    pipeline, live, data, _ = host

    def wrong(*args):
        t = track(*args)
        if change == "missing":
            return None
        updates = {"actor": "other", "provider": "solver-v1", "points": (), "media": media()}
        if change == "confidence":
            return t.model_copy(
                update={"points": (t.points[0].model_copy(update={"confidence": 2}),) * 16}
            )
        return t.model_copy(update={change: updates[change]})

    live[0] = replace(live[0], track=wrong)
    with pytest.raises(ValueError):
        pipeline.reconstruct(data)


@pytest.mark.parametrize(
    "change",
    [
        "frame",
        "revision",
        "source_id",
        "sequence_id",
        "space",
        "units",
        "timebase",
        "joints",
        "frames",
        "actor",
    ],
)
def test_wrong_decode(host, change):
    pipeline, live, data, _ = host
    clip = Decoded.model_validate_json(data)
    values = {
        "frame": 2,
        "revision": "r2",
        "source_id": "other",
        "sequence_id": "other",
        "space": "z-up",
        "units": "cm",
        "timebase": Timebase(numerator=1, denominator=30),
    }
    if change in values:
        clip = clip.model_copy(
            update={"reference": clip.reference.model_copy(update={change: values[change]})}
        )
    else:
        clip = clip.model_copy(
            update={
                change: {
                    "frames": clip.frames[:3],
                    "actor": "other",
                    "joints": clip.joints[::-1],
                }[change]
            }
        )
    data = clip.model_dump_json().encode()
    live[0] = replace(
        live[0],
        media=live[0].media.model_copy(update={"source_sha256": sha256(data).hexdigest()}),
    )
    with pytest.raises(ValueError):
        pipeline.reconstruct(data)


@pytest.mark.parametrize(
    "change", ["grant", "switch", "callback", "project", "rig", "unlisted", "revoke"]
)
def test_live_approval(host, change):
    pipeline, live, data, session = host
    a = live[0]

    def during(t):
        if change == "switch":
            session.switch({"project": "demo", "capability": "motion"})
        if change == "callback":
            live[0] = replace(live[0], solve=solve)
        if change == "revoke":
            live[0] = None
        return solve(t)

    a = replace(a, solve=during)
    if change == "grant":
        a = replace(a, grant=ProviderGrant(a.grant.selection, frozenset({"decode-v1"})))
    if change == "unlisted":
        a = replace(a, tracker_id="other-v1")
    if change in ("project", "rig"):
        key = "project" if change == "project" else "skeleton"
        a = replace(
            a,
            media=a.media.model_copy(
                update={"reference": a.media.reference.model_copy(update={key: "other-v1"})}
            ),
        )
    live[0] = a
    with pytest.raises(PermissionError):
        pipeline.reconstruct(data)
    assert pipeline.last is None


def test_explicit_native_16_axes_and_gap(host):
    pipeline, live, data, _ = host
    a = live[0]
    decoded = a.decode(data)
    row = (None,) + decoded.frames[3][1:]
    clip = decoded.model_copy(update={"frames": decoded.frames[:3] + (row,)})
    native = JointAdapter(
        source_rig="rig-16-v1",
        source_order=clip.joints,
        target_rig="rig-16-v1",
        target_order=clip.joints,
        source_space="z-up",
        target_space="z-up",
    )
    assert native(clip.model_dump_json().encode()) == clip
    data = clip.model_dump_json().encode()
    calls = []

    def detect(source, decoded):
        observed = track(source, decoded)
        if calls:
            return observed
        return observed.model_copy(update={"points": (None,) * 16})

    def counted(observed):
        calls.append(observed)
        return solve(observed)

    live[0] = replace(
        a,
        media=a.media.model_copy(update={"source_sha256": sha256(data).hexdigest()}),
        decode=native,
        track=detect,
        solve=counted,
    )
    saved = pipeline.reconstruct(data)
    assert "point15" not in saved.pose.positions
    with pytest.raises(ValueError, match="fabricated_detection"):
        pipeline.reconstruct(data)
    assert len(calls) == 1
    assert pipeline.last is saved


@pytest.mark.parametrize("scenario", ["view", "citation", "withdraw", "groups"])
def test_reopen_approved_actor_from_reconstruction(host, scenario):
    from kinelab.movement_library import MovementLibrary, Segment, Taxonomy

    pipeline, live, data, session = host
    selected = live[0].grant.selection
    result = pipeline.reconstruct(data)
    media = result.track.media
    start = media.reference
    actor = result.track.actor
    sources = {
        (start.source_id, start.sequence_id): (
            start.model_copy(update={"frame": 0}),
            media.frames,
        )
    }
    subjects = {(start, start.frame + 1): frozenset({actor})}
    catalog = Taxonomy.model_validate(
        {
            "project": selected.project,
            "version": selected.extensions.taxonomy,
            "entries": [{"code": "step", "label": "Step"}],
        }
    )

    def reopen():
        return MovementLibrary(
            session,
            selected,
            catalog,
            db=selected.root / "library.db",
            approved_catalog=catalog.fingerprint,
            resolve=lambda source, sequence: sources.get((source, sequence)),
            resolve_subjects=lambda ref, stop: subjects.get((ref, stop), frozenset()),
        )

    library = reopen()
    segment = Segment(
        subject_id=actor,
        start=start,
        stop=start.frame + 1,
        taxonomy=catalog.version,
        annotations=selected.extensions.annotations,
        code="step",
    )
    pending = library.add("step-1", segment)
    assert library.dataset(subject_id=actor) == ()
    approved = library.review(pending, "approved")
    reopened = reopen()
    assert reopened.dataset() == ()
    assert reopened.dataset(subject_id=actor) == (approved,)
    saved = reopened.dataset(subject_id=actor)[0].segment
    assert saved.start == start and saved.stop == 4
    clock = saved.start.timebase
    assert saved.start.frame * Fraction(clock.numerator, clock.denominator) == Fraction(
        3003, 30000
    )
    from kinelab.admission import Policy, Source
    from kinelab.motion_training import MotionStudy
    from kinelab.pool import Window
    from kinelab.quality import Limit, QualityPlan, Reading, Visibility
    from kinelab.training_run import inspect_checkpoint

    source = Source(
        "clip", media.source_sha256, frozenset({"train"}), frozenset({actor}), "train", ()
    )
    clip = Decoded.model_validate_json(data)
    held_data = (
        clip.model_copy(
            update={
                "actor": "other",
                "reference": clip.reference.model_copy(
                    update={"source_id": "held", "frame": 2}
                ),
            }
        )
        .model_dump_json()
        .encode()
    )
    held = replace(
        source,
        id="held",
        sha256=sha256(held_data).hexdigest(),
        participants=frozenset({"other"}),
        split="validation",
        purposes=frozenset({"evaluate"}),
    )
    extra_data = held_data.replace(b'"held"', b'"third"').replace(b'"other"', b'"third"')
    extra = replace(
        held,
        id="third",
        sha256=sha256(extra_data).hexdigest(),
        participants=frozenset({"third"}),
    )
    multiple = scenario == "groups"
    policy = Policy(
        "v1",
        frozenset({actor, "other", "third"}),
        (source, held, extra) if multiple else (source, held),
    )
    limits = tuple(
        Limit(family=k, unit=u, direction="maximum", value=5)
        for k, u in (
            ("floor", "mm"),
            ("reprojection", "px"),
            ("recovery", "s"),
            ("clearance", "cm"),
        )
    )
    window = Window(
        source="clip",
        family="step",
        plan=QualityPlan(
            actors=(actor,), start_frame=3, end_frame=4, max_hidden_frames=0, limits=limits
        ),
        visibility=(Visibility(actor=actor, start_frame=3, end_frame=4, visible=True),),
        readings=tuple(
            Reading(actor=actor, family=l.family, unit=l.unit, value=1) for l in limits
        ),
    )
    grants = set()
    study = MotionStudy(
        pipeline,
        reopened,
        lambda: policy,
        lambda name: data if name == "clip" else extra_data if name == "third" else held_data,
        grants.__contains__,
    )

    def freeze():
        return study.freeze(
            approved,
            window,
            {"clip": "capture", "held": "other", **({"third": "third"} if multiple else {})},
            "point15",
            seed=3,
            budget=2,
            run_id="demo",
        )

    original = policy
    policy = replace(
        policy,
        sources=(source, replace(held, participants=source.participants), *policy.sources[2:]),
    )
    with pytest.raises(ValueError, match="split_conflict"):
        freeze()
    policy = original
    plan = freeze()
    root = selected.root / "run"
    root.mkdir()
    with pytest.raises(ValueError, match="approval"):
        study.advance(root, plan, None, confirmed=True)
    grants.add(plan.recipe.fingerprint)
    with pytest.raises(PermissionError):
        study.advance(root, plan, None, confirmed=False)
    first = study.advance(root, plan, None, confirmed=True)
    saved_first = inspect_checkpoint(root, first)
    data_before = data
    data = b"changed"
    with pytest.raises(ValueError, match="approval"):
        study.advance(root, plan, first, confirmed=True)
    assert inspect_checkpoint(root, first) == saved_first
    assert not (root / "attempt-2").exists()
    data = data_before
    plan = type(plan).model_validate_json(plan.model_dump_json())
    last = study.advance(root, plan, first, confirmed=True)
    checkpoint = inspect_checkpoint(root, last)
    assert checkpoint.losses[1] < checkpoint.losses[0]
    prediction = study.predict(root, plan, last)
    assert prediction.checkpoint_sha256 == last.digest

    a, b = checkpoint.state.weights
    assert prediction.value == pytest.approx(b * tanh(a))
    assert prediction.plan.evidence.review == approved
    from kinelab.film_review import FilmReview
    from kinelab.model_review import MotionExperiment

    ref = start.model_copy(update={"source_id": "held", "frame": 2})
    binding = replace(
        live[0],
        actor="other",
        media=media.model_copy(update={"reference": ref, "source_sha256": held.sha256}),
        track=lambda m, c: track(m, c.model_copy(update={"actor": "actor"})).model_copy(
            update={"actor": "other"}
        ),
        solve=lambda t: solve(t).model_copy(update={"positions": ((2, 2, 3),) + (None,) * 15}),
    )
    validation = MotionHost(session, selected, lambda: binding)
    run = MotionExperiment(study, root, plan, first, last, (validation,))
    validation.reconstruct(held_data)
    if multiple:
        other_binding = replace(
            binding,
            actor="third",
            media=binding.media.model_copy(
                update={
                    "reference": ref.model_copy(update={"source_id": "third"}),
                    "source_sha256": extra.sha256,
                }
            ),
            track=lambda m, c: binding.track(m, c).model_copy(update={"actor": "third"}),
        )
        third = MotionHost(session, selected, lambda: other_binding)
        third.reconstruct(extra_data)
        run = replace(run, hosts=(validation, third))
    key = run.fingerprint()
    grants.add(key)
    if multiple:
        from importlib.util import find_spec

        if not find_spec("scipy"):
            with pytest.raises(ValueError, match="analysis_unavailable"):
                run.save(key)
            assert not (root / key).exists()
        else:
            run.save(key)
            assert run.reopen(key).metric.support == 2
        return
    saved_path = run.save(key)
    report = run.reopen(key)
    assert report.metric.status == "insufficient"
    assert report.samples[0].candidate.value == pytest.approx(b * tanh(2 * a))
    viewer = FilmReview(lambda name: run.film(key, name), project="demo")
    film = viewer.load("held")
    assert viewer.open_play("held", film.review_ref)["mode"] == "comparison"
    assert viewer.inspect_play(film.review_ref)["finding"] == film.finding
    left, right = run.playback(key, film, 2)
    assert right.positions == {"point15": (2, 2, report.samples[0].candidate.value)}
    assert left.positions["point15"][2] == report.samples[0].baseline.value
    with pytest.raises(ValueError):
        run.playback(key, film, 1)
    with pytest.raises(ValueError):
        run.playback(key, film.model_copy(update={"source_sha256": "0" * 64}), 2)
    assert film.prediction.checkpoint_sha256 == last.digest
    assert film.events.samples[0].source_tick == 2
    assert str(report.samples[0].candidate.value) in film.finding
    with pytest.raises(ValueError):
        replace(run, hosts=()).reopen(key)
    if scenario == "view":
        page = run.viewer(key, film, 2)
        assert page.name == film.viewer
        assert "<svg" in page.read_text() and "<table" in page.read_text()
        return
    if scenario == "citation":
        assert viewer.cite_moment(film.review_ref, 3)["status"] == "unavailable"
        return
    blind = run.blind(key)
    assert "checkpoint" not in str(blind)
    receipt = run.decide(key, blind, "left")
    assert run.choice(key) == ("baseline" if blind[1][0][0] == left else "candidate")
    grants.remove(key)
    held_data += b" "
    with pytest.raises(PermissionError):
        run.withdraw(key, "invalid")
    run.withdraw(key, receipt)
    grants.add(key)
    held_data = held_data[:-1]
    assert run.choice(key) is None
    before = saved_path.read_bytes()
    held_data += b" "
    assert viewer.load("held") is None
    assert saved_path.read_bytes() == before
    held_data = held_data[:-1]
    assert run.reopen(key) == report
    saved_path.write_bytes(before + b" ")
    assert viewer.load("held") is None
    policy = replace(original, revision="v2")
    with pytest.raises(ValueError, match="movement_changed"):
        study.predict(root, plan, last)
    policy = original
    control = selected.root / "control"
    control.mkdir()
    assert (
        study.advance(
            control, plan, study.advance(control, plan, None, confirmed=True), confirmed=True
        )
        == last
    )
    grants.clear()
    with pytest.raises(ValueError, match="approval"):
        study.predict(root, plan, last)
    grants.add(plan.recipe.fingerprint)
    binding = live[0]
    live[0] = None
    with pytest.raises(PermissionError):
        study.predict(root, plan, last)
    live[0] = binding
    subjects.clear()
    with pytest.raises(ValueError, match="approval"):
        study.advance(root, plan, first, confirmed=True)
    with pytest.raises(ValueError, match="subject_unavailable"):
        reopened.dataset(subject_id=actor)
    subjects[start, saved.stop] = frozenset({actor})
    sources.clear()
    with pytest.raises(ValueError, match="source_unavailable"):
        reopened.dataset(subject_id=actor)

    with pytest.raises(ValueError, match="source_unavailable"):
        study.predict(root, plan, last)
    assert inspect_checkpoint(root, last) == checkpoint
