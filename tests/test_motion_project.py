import asyncio
from fractions import Fraction
from hashlib import sha256

import pytest

from kinelab.event_list import DisplayedSample, EventList, WindowRef
from kinelab.film_review import Film
from kinelab.film_session import FilmSession
from kinelab.observed_motion import Timebase


def turn():
    return Film(
        play_id="turn",
        title="Turn",
        description="A turn.",
        finding="Source only.",
        evidence_revision="c" * 64,
        source_sha256=sha256(b"video").hexdigest(),
        frames=60,
        fps=Fraction(30),
        events=EventList(
            window=WindowRef(
                project="demo", recording_id="turn", revision="v1", interval_id="all"
            ),
            source_timebase=Timebase(numerator=1, denominator=30),
            samples=(DisplayedSample(displayed_sample=0, seconds=Fraction(0), source_tick=0),),
        ),
    )


def host(registry, operator="one", feedback=True):
    from kinelab.film_studio import FilmStudio
    from kinelab.motion_project import MotionProject, TrackReport, TrainingRecipe

    film = turn()
    session = FilmSession(
        lambda _: film,
        ("turn",),
        registry.parent / "test.db",
        None,
        project="demo",
        operator=operator,
        feedback=feedback,
        share_pause=False,
        studio=FilmStudio(
            '{"studio":true}', lambda _: b"video", lambda _: [[[[0, 1, 2]] * 17] * 31] * 2
        ),
    )
    runs = []
    return MotionProject(
        registry,
        "demo",
        session,
        lambda: {"step": (registry.parent / "term").read_text()},
        lambda _: TrackReport(31, 2, (), ("step",), {}),
        lambda _: TrainingRecipe("demo", 3, "One sample"),
        lambda play, ref: runs.append(ref),
        lambda ref: {"state": "queued" if runs == [ref] else "not_started"},
    )


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "projects.toml"
    path.write_text("""schema="projects-v1"
[projects.demo]
root="."
policy_version="v1"
capabilities=["motion","feedback"]
operator="one"
plays=["turn"]
""")
    (tmp_path / "term").write_text("Step")
    return path


def test_stale_catalog_and_revocation(registry):
    project = host(registry)
    project.search_movements("step")
    pause = project.session.pause("turn", turn().review_ref, 0)["pause_id"]
    ref = project.preview_training("turn")["request_ref"]
    (registry.parent / "term").write_text("Changed")
    with pytest.raises(ValueError):
        project.label_moment(pause, "step")
    with pytest.raises(ValueError):
        project.training_status(ref)
    registry.write_text(registry.read_text().replace('"one"', '"other"'))
    with pytest.raises(ValueError):
        project.search_movements("step")


def test_operator_cannot_reopen_another_run(registry):
    ref = host(registry).preview_training("turn")["request_ref"]
    registry.write_text(registry.read_text().replace('"one"', '"two"'))
    other = host(registry, operator="two")
    with pytest.raises(ValueError):
        other.training_status(ref)


def test_no_label_tools_without_feedback(registry):
    registry.write_text(registry.read_text().replace(',"feedback"', ""))
    project = host(registry, feedback=False)
    tools = []
    project.register_tools(lambda name, *args, **kwargs: tools.append(name))
    assert "label_moment" not in tools and "list_labels" not in tools
    with pytest.raises(ValueError):
        project.list_labels("turn")


def test_revocation_during_confirmation(registry):
    from types import SimpleNamespace

    project = host(registry)
    ref = project.preview_training("turn")["request_ref"]

    async def revoke(**kwargs):
        registry.write_text(registry.read_text().replace('"one"', '"two"'))
        return SimpleNamespace(action="accept", content={"confirm": True})

    with pytest.raises(ValueError):
        asyncio.run(project.start_training(revoke, ref))
    assert project.status(ref)["state"] == "not_started"


def test_live_viewer_revocation(registry):
    from urllib.error import HTTPError
    from urllib.request import urlopen

    with host(registry).session as session:
        url = session.watch_play("turn")["url"]
        with urlopen(url, timeout=3) as response:
            assert response.status == 200
        original = registry.read_text()
        registry.write_text(original.replace('"one"', '"other"'))
        with pytest.raises(HTTPError) as denied:
            urlopen(url, timeout=3)
        assert denied.value.code == 404
        registry.write_text(original)
        with pytest.raises(ValueError):
            session.list_feedback("turn")


@pytest.mark.parametrize("outcome", ["not_started", "unknown", "queued"])
def test_launch_failure_needs_confirmed_no_start_and_new_preview(registry, outcome):
    from types import SimpleNamespace

    project = host(registry)
    ref = project.preview_training("turn")["request_ref"]
    attempts = []
    state = "not_started"

    async def approve(**kwargs):
        return SimpleNamespace(action="accept", content={"confirm": True})

    def launch(play, request):
        nonlocal state
        attempts.append(request)
        if len(attempts) == 1:
            state = outcome
            raise RuntimeError("launch failed")
        state = "queued"

    project.launch = launch
    project.status = lambda _: {"state": state}
    with pytest.raises(RuntimeError):
        asyncio.run(project.start_training(approve, ref))
    if outcome == "not_started":
        with pytest.raises(ValueError):
            asyncio.run(project.start_training(approve, ref))
    state = "not_started"
    project.preview_training("turn")
    asyncio.run(project.start_training(approve, ref))
    asyncio.run(project.start_training(approve, ref))
    assert attempts == [ref] * (2 if outcome == "not_started" else 1)


@pytest.mark.parametrize("answer", ["accept", "decline", None])
def test_project_tools(registry, answer):
    import sys
    from pathlib import Path

    import kinelab

    mcp = pytest.importorskip("mcp")
    from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID

    async def trial():
        launch = mcp.StdioServerParameters(
            command=sys.executable,
            env={"PYTHONPATH": str(Path(kinelab.__file__).parents[1])},
            args=["-B", __file__, str(registry)],
        )
        messages = []

        async def confirm(context, params):
            messages.append(params.message)
            return mcp.types.ElicitResult(action=answer, content={"confirm": True})

        async with (
            mcp.stdio_client(launch) as streams,
            mcp.ClientSession(
                *streams,
                extensions={EXTENSION_ID: {"mimeTypes": [APP_MIME_TYPE]}},
                elicitation_callback=confirm if answer else None,
            ) as chat,
        ):
            await chat.initialize()
            tools = (await chat.list_tools()).tools
            assert len({t.name for t in tools}) == 18
            assert {
                t.name for t in tools if t.meta and t.meta["ui"].get("visibility") == ["app"]
            } == {"studio_data", "studio_pause"}

            async def call(name, **args):
                result = await chat.call_tool(name, args)
                assert not result.is_error, result.content
                return result.structured_content

            assert (await call("open_project", project="demo"))["movements"] == 1
            assert (await call("search_movements", query="step"))["total"] == 1
            play = {"play_id": "turn"}
            report = await call("track_play", **play)
            await call("open_play", **play)
            await call(
                "studio_pause",
                **play,
                review_ref=report["review_ref"],
                viewer="a" * 32,
                sequence=1,
                frame=0,
            )
            pause = (await call("current_pause"))["pause_id"]
            for _ in range(2):
                await call("label_moment", pause_id=pause, code="step")
            assert (await call("list_labels", **play))["labels"] == [
                {"frame": 0, "code": "step", "movement": "Step"}
            ]
            ref = (await call("preview_training", **play))["request_ref"]
            args = {"request_ref": ref}
            result = await chat.call_tool("start_training", args)
            if answer == "accept":
                assert result.structured_content["state"] == "queued"
                await call("start_training", **args)
                assert len(messages) == 1 and ref in messages[0]
            else:
                assert result.structured_content["status"] == "blocked"
            state = (await call("training_status", **args))["state"]
            assert state == ("queued" if answer == "accept" else "not_started")

            if answer == "accept":
                await call("list_feedback", **play)
                registry.unlink()
                for name in ("open_play", "list_feedback"):
                    assert (await chat.call_tool(name, play)).is_error

    asyncio.run(trial())


if __name__ == "__main__":
    import sys
    from pathlib import Path

    from kinelab.film_review import serve_films

    project = host(Path(sys.argv[1]))
    with project.session as session:
        asyncio.run(
            serve_films(
                session.film,
                session.plays,
                session=session,
                project=session.project,
                motion_project=project,
            )
        )
