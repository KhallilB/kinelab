import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest

import kinelab
from kinelab.event_list import DisplayedSample, EventList, WindowRef
from kinelab.film_review import Film, FilmReview, Prediction, serve_films
from kinelab.film_view import film_page
from kinelab.observed_motion import Timebase


def sample(key, paired=False):

    return Film(
        play_id=key,
        title="Turn <left>",
        description="The partner follows.",
        evidence_revision="c" * 64,
        source_sha256=sha256(b"original").hexdigest(),
        events=EventList(
            window=WindowRef(
                project="demo", recording_id=key, revision="r1", interval_id="all"
            ),
            source_timebase=Timebase(numerator=1, denominator=30),
            samples=(
                DisplayedSample(displayed_sample=15, seconds=Fraction(1, 2), source_tick=15),
            ),
        ),
        frames=60,
        fps=Fraction(30),
        finding="One source only.",
        prediction=Prediction(
            first_frame=20,
            movie_sha256=sha256(b"paired").hexdigest(),
            checkpoint_sha256="d" * 64,
        )
        if paired
        else None,
    )


def test_switch_cannot_cite_previous_prediction_or_fallback_after_failed_open():

    films = {"turn": sample("turn", True), "walk": sample("walk")}
    reader = FilmReview(films.get, project="demo")
    first = reader.open_play("turn")
    assert first["mode"] == "comparison"
    assert "finding" not in first
    ref = first["review_ref"]
    assert reader.cite_moment(ref, 19)["stage"] == "opening"
    assert reader.cite_moment(ref, 20)["stage"] == "prediction"
    second = reader.open_play("walk")
    assert second["mode"] == "source_only"
    assert reader.inspect_play(ref)["status"] == "unavailable"
    assert reader.open_play("absent")["status"] == "unavailable"
    assert reader.inspect_play(second["review_ref"])["status"] == "unavailable"
    assert reader.open_play("walk", ref)["status"] == "unavailable"


def test_reopen_rechecks_host_and_binds_reference_to_evidence_and_cut():

    film = sample("turn", True)
    films = {"turn": film}
    ref = FilmReview(films.get, project="demo").open_play("turn")["review_ref"]
    fresh = FilmReview(films.get, project="demo")
    assert fresh.open_play("turn", ref)["review_ref"] == ref
    assert fresh.inspect_play(ref)["finding"] == "One source only."
    for replacement in [
        None,
        sample("walk"),
        film.model_copy(update={"evidence_revision": "e" * 64}),
    ]:
        films["turn"] = replacement
        assert fresh.inspect_play(ref)["status"] == "unavailable"
        films["turn"] = film
        assert fresh.inspect_play(ref)["status"] == "unavailable"
        fresh.open_play("turn", ref)


def test_citation_is_on_exact_clock_and_does_not_invent_observations():

    reader = FilmReview({"walk": sample("walk")}.get, project="demo")
    ref = reader.open_play("walk")["review_ref"]
    hit = reader.cite_moment(ref, 15)
    assert hit["stage"] == "source" and hit["seconds"] == "1/2"
    assert hit["sample"]["source_tick"] == 15
    assert reader.cite_moment(ref, 14)["sample"] is None
    for invalid in (-1, 60, True, 3.5):
        reader.open_play("walk", ref)
        assert reader.cite_moment(ref, invalid)["status"] == "unavailable"


def test_bad_clock_is_refused():

    data = sample("turn").model_dump()
    with pytest.raises(ValueError):
        Film(**{**data, "fps": Fraction(60)})


def test_stdio_selection_and_citations():
    mcp = pytest.importorskip("mcp")
    import asyncio

    async def trial():
        launch = mcp.StdioServerParameters(
            command=sys.executable,
            env={"PYTHONPATH": str(Path(kinelab.__file__).parents[1])},
            args=[
                "-B",
                "-c",
                f"import runpy; runpy.run_path({str(Path(__file__))!r},run_name='__main__')",
            ],
        )
        async with mcp.stdio_client(launch) as streams, mcp.ClientSession(*streams) as chat:
            await chat.initialize()
            tools = (await chat.list_tools()).tools
            assert {t.name for t in tools} == {
                "list_plays",
                "open_play",
                "inspect_play",
                "cite_moment",
            }
            assert all(t.annotations.read_only_hint for t in tools)
            reply = await chat.call_tool("open_play", {"play_id": "turn"})
            assert reply.structured_content == json.loads(reply.content[0].text)
            ref = reply.structured_content["review_ref"]
            assert (
                await chat.call_tool("cite_moment", {"review_ref": ref, "frame": 21})
            ).structured_content["stage"] == "prediction"
            assert (
                await chat.call_tool("open_play", {"play_id": "walk", "path": "private"})
            ).is_error
            assert (await chat.call_tool("inspect_play", {"review_ref": ref})).is_error

    asyncio.run(trial())


def test_sheet_embeds_only_verified_movie_and_escapes_labels():
    import hashlib

    film = sample("turn")
    with pytest.raises(ValueError):
        film_page(film, b"swapped")
    movie = b"synthetic movie"
    film = film.model_copy(update={"source_sha256": hashlib.sha256(movie).hexdigest()})
    html = film_page(film, movie)
    assert "Turn &lt;left&gt;" in html and "Turn <left>" not in html
    assert film.review_ref in html and "data:video/mp4;base64," in html
    with pytest.raises(ValueError):
        film_page(
            film.model_copy(update={"prediction": sample("turn", True).prediction}), movie
        )


if __name__ == "__main__":
    import asyncio

    asyncio.run(
        serve_films(
            {"turn": sample("turn", True), "walk": sample("walk")}.get,
            ("turn", "walk"),
            project="demo",
        )
    )


def test_pause_is_shared_but_only_current_feedback_survives_restarts(tmp_path):
    from kinelab.film_session import FilmSession

    films = {"turn": sample("turn", True), "walk": sample("walk")}
    db = tmp_path / "review.db"

    def connect():
        return FilmSession(
            films.get,
            tuple(films),
            db,
            lambda film: b"paired" if film.prediction else b"original",
            project="demo",
            operator="one",
            feedback=True,
        )

    viewer, chat = connect(), connect()
    turn = films["turn"]
    viewer.update(turn, "one", 1, None)
    with pytest.raises(ValueError):
        chat.current_pause()
    viewer.update(turn, "one", 2, 21)
    moment = chat.current_pause()
    assert moment["stage"] == "prediction" and moment["frame"] == 21
    key = moment["pause_id"]
    original = "The turn feels early.\nWatch both players."
    with pytest.raises(ValueError):
        chat.save_feedback(key, " ")
    saved = chat.save_feedback(key, original)
    assert chat.save_feedback(key, original) == saved
    viewer.update(turn, "one", 3, None)
    with pytest.raises(ValueError):
        chat.save_feedback(key, "after resume")
    with pytest.raises(ValueError):
        viewer.update(turn, "one", 2, 21)
    viewer.update(films["walk"], "two", 1, 18)
    with pytest.raises(ValueError):
        viewer.update(turn, "one", 4, 9)
    assert chat.current_pause()["play_id"] == "walk"
    assert connect().list_feedback("walk")["notes"] == []
    notes = connect().list_feedback("turn")["notes"]
    assert len(notes) == 1 and notes[0]["observation"] == original and notes[0]["frame"] == 21
    films["turn"] = turn.model_copy(update={"evidence_revision": "e" * 64})
    assert connect().list_feedback("turn")["notes"] == []
    del films["walk"]
    with pytest.raises(ValueError):
        chat.current_pause()


def test_live_review_only_accepts_local_current_pauses(tmp_path):
    import hashlib
    from contextlib import closing
    from http.client import HTTPConnection
    from urllib.parse import urlsplit

    from kinelab.film_session import FilmSession

    blob = b"movie"
    film = sample("turn").model_copy(update={"source_sha256": hashlib.sha256(blob).hexdigest()})
    films = {"turn": film}
    with FilmSession(
        films.get, ("turn",), tmp_path / "db", lambda _: blob, project="demo", operator="one"
    ) as live:
        url = urlsplit(live.watch_play("turn")["url"])

        def call(method, path, origin="", frame=0):
            with closing(HTTPConnection(url.hostname, url.port, timeout=5)) as client:
                client.request(
                    method,
                    path,
                    json.dumps({"viewer": "a" * 32, "sequence": 1, "frame": frame}),
                    {"Origin": origin, "Content-Type": "application/json"},
                )
                res = client.getresponse()
                return res.status, res.read()

        status, html = call("GET", url.path)
        assert status == 200 and b"Copy for chat" not in html
        origin = "http://" + url.netloc
        assert call("POST", url.path, "https://elsewhere.invalid")[0] == 403
        assert call("POST", "/", origin)[0] != 200
        for bad in [True, -1, 60, 0.5]:
            assert call("POST", url.path, origin, bad)[0] != 200
        assert call("POST", url.path, origin, 19)[0] == 200
        assert live.current_pause()["frame"] == 19
        films.clear()
        assert call("GET", url.path)[0] != 200


def test_studio_rejects_wrong_sources_and_incomplete_tracks():
    from hashlib import sha256

    from kinelab.film_studio import FilmStudio

    film = sample("walk").model_copy(update={"source_sha256": sha256(b"video").hexdigest()})
    tracks = [[[[0, 1, 2]] * 17] * 31 for _ in range(2)]
    studio = FilmStudio('{"studio":true}', lambda _: b"video", lambda _: tracks)
    assert studio.data(film, 0)["first"] is None
    assert studio.data(film, 1)["part"] == "dmlkZW8="
    assert "<left>" not in studio.page(film)
    for index in (True, -1, 2):
        with pytest.raises(ValueError):
            studio.data(film, index)
    with pytest.raises(ValueError):
        studio.data(sample("walk"), 1)
    tracks[1].pop()
    with pytest.raises(ValueError):
        studio.data(film, 0)


def test_scoped_restart(tmp_path, capsys):
    from kinelab.film_cli import film_main
    from kinelab.film_session import FilmSession

    films = {"turn": sample("turn")}

    def connect(operator="one", project="demo"):
        return FilmSession(
            films.get,
            ("turn",),
            tmp_path / "db",
            lambda film: b"paired" if film.prediction else b"original",
            project=project,
            operator=operator,
            feedback=True,
        )

    with connect() as session:
        ref = session.film("turn").review_ref
        args = ["pause", "turn", ref, "15"]
        assert film_main(session, args + ["--json"]) == 0
        moment = json.loads(capsys.readouterr().out)
        assert moment["seconds"] == "1/2"
        with connect("two") as other, pytest.raises(ValueError):
            other.current_pause()
        assert film_main(session, ["save", moment["pause_id"], "Late turn"]) != 0
        assert session.list_feedback("turn")["notes"] == []
        session.save_feedback(moment["pause_id"], "Late turn")
    with connect() as reopened, connect("two") as other, connect(project="other") as wrong:
        assert reopened.list_feedback("turn")["notes"][0]["frame"] == 15
        assert other.list_feedback("turn")["notes"] == []
        with pytest.raises(ValueError):
            wrong.film("turn")
        films["turn"] = sample("turn", True)
        assert film_main(reopened, args) != 0
        assert reopened.list_feedback("turn")["notes"] == []


def test_terminal_restart_and_revocation(tmp_path, monkeypatch, capsys):
    from kinelab.cli import main

    registry = tmp_path / "projects.toml"
    registry.write_text(
        'schema="projects-v1"\n[projects.demo]\nroot="."\npolicy_version="v1"\ncapabilities=["motion","feedback"]\noperator="one"\nplays=["turn"]\n'
    )
    film = sample("turn")
    (tmp_path / "turn.json").write_text(film.model_dump_json())
    (tmp_path / "turn.mp4").write_bytes(b"original")

    def run(*args, expected=0):
        monkeypatch.setattr(
            sys, "argv", ["kinelab", "film", str(registry), "demo", *args, "--json"]
        )
        assert main() == expected
        return json.loads(capsys.readouterr().out)

    ref = run("open", "turn")["review_ref"]
    pause = run("pause", "turn", ref, "15")
    run("save", pause["pause_id"], "Late turn", "--confirm")
    note = run("notes", "turn")["notes"][0]
    assert run("cite", "turn", ref, str(note["frame"]))["sample"]["source_tick"] == 15
    registry.write_text(registry.read_text().replace('"motion","feedback"', '"coverage"'))
    assert run("notes", "turn", expected=1)["status"] == "unavailable"


def serve_native(db):
    import asyncio
    import hashlib

    from kinelab.film_session import FilmSession
    from kinelab.film_studio import FilmStudio

    blob = b"video"
    film = sample("turn").model_copy(update={"source_sha256": hashlib.sha256(blob).hexdigest()})
    films = {
        "turn": film,
        "walk": sample("walk").model_copy(update={"source_sha256": film.source_sha256}),
    }
    tracks = [[[[0, 1, 2]] * 17] * 31 for _ in range(2)]
    studio = FilmStudio('<html>{"studio":true}</html>', lambda _: blob, lambda _: tracks)
    with FilmSession(
        films.get,
        tuple(films),
        db,
        lambda _: blob,
        project="demo",
        operator="one",
        feedback=True,
        studio=studio,
    ) as session:
        asyncio.run(serve_films(films.get, session.plays, session=session, project="demo"))


def test_native_and_fallback(tmp_path):
    import asyncio

    mcp = pytest.importorskip("mcp")
    from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID

    async def trial():
        launch = mcp.StdioServerParameters(
            command=sys.executable,
            env={"PYTHONPATH": str(Path(kinelab.__file__).parents[1])},
            args=[
                "-B",
                "-c",
                f"import runpy,pathlib; runpy.run_path({__file__!r})['serve_native'](pathlib.Path({str(tmp_path / 'db')!r}))",
            ],
        )
        extensions = {EXTENSION_ID: {"mimeTypes": [APP_MIME_TYPE]}}
        async with (
            mcp.stdio_client(launch) as streams,
            mcp.ClientSession(*streams, extensions=extensions) as chat,
        ):
            await chat.initialize()
            assert {t.name for t in (await chat.list_tools()).tools} == {
                "list_plays",
                "open_play",
                "inspect_play",
                "cite_moment",
                "watch_play",
                "current_pause",
                "pause_play",
                "save_feedback",
                "list_feedback",
                "studio_data",
                "studio_pause",
                "studio_feedback",
            }
            uri = (await chat.list_resources()).resources[0].uri
            shell = (await chat.read_resource(uri)).contents[0]
            assert shell.mime_type == APP_MIME_TYPE and "turn" not in shell.text
            ready = (await chat.call_tool("watch_play", {"play_id": "turn"})).structured_content
            assert "url" not in ready
            selected = {"play_id": "turn", "review_ref": ready["review_ref"]}
            assert (await chat.call_tool("current_pause", {})).is_error
            media = await chat.call_tool("studio_data", {**selected, "index": 1})
            assert media.meta["data"]["part"] == "dmlkZW8=" and not media.content
            assert not (
                await chat.call_tool(
                    "studio_pause", {**selected, "viewer": "a" * 32, "sequence": 1, "frame": 15}
                )
            ).is_error
            moment = (await chat.call_tool("current_pause", {})).structured_content
            args = {"pause_id": moment["pause_id"], "observation": "Late turn"}
            walk = (await chat.call_tool("watch_play", {"play_id": "walk"})).structured_content
            assert (await chat.call_tool("current_pause", {})).is_error
            assert (await chat.call_tool("save_feedback", {**args, "confirm": True})).is_error
            assert (
                await chat.call_tool(
                    "studio_pause", {**selected, "viewer": "a" * 32, "sequence": 2, "frame": 17}
                )
            ).is_error
            assert not (
                await chat.call_tool(
                    "studio_data",
                    {"play_id": "walk", "review_ref": walk["review_ref"], "index": 0},
                )
            ).is_error
            assert not (await chat.call_tool("open_play", selected)).is_error
            assert (await chat.call_tool("current_pause", {})).structured_content == moment
            assert (await chat.call_tool("save_feedback", args)).is_error
            assert not (
                await chat.call_tool("save_feedback", {**args, "confirm": True})
            ).is_error
            saved = await chat.call_tool("studio_feedback", selected)
            assert (
                not saved.content
                and saved.meta["data"]["notes"][0]["observation"] == "Late turn"
            )
        async with mcp.stdio_client(launch) as streams, mcp.ClientSession(*streams) as chat:
            await chat.initialize()
            notes = (
                await chat.call_tool("list_feedback", {"play_id": "turn"})
            ).structured_content
            frame = notes["notes"][0]["frame"]
            replay = await chat.call_tool("watch_play", {**selected, "frame": frame})
            assert replay.structured_content["url"].endswith("#frame=15")
            assert (
                await chat.call_tool(
                    "watch_play", {**selected, "review_ref": "0" * 64, "frame": frame}
                )
            ).is_error

    asyncio.run(trial())


def test_revoking_only_feedback_stops_open_session(tmp_path):
    from kinelab.film_cli import project_session

    registry = tmp_path / "projects.toml"
    registry.write_text(
        'schema="projects-v1"\n[projects.demo]\nroot="."\npolicy_version="v1"\ncapabilities=["motion","feedback"]\noperator="one"\nplays=["turn"]\n'
    )
    film = sample("turn")
    (tmp_path / "turn.json").write_text(film.model_dump_json())
    (tmp_path / "turn.mp4").write_bytes(b"original")
    with project_session(registry, "demo") as session:
        moment = session.pause("turn", film.review_ref, 15)
        registry.write_text(registry.read_text().replace(',"feedback"', ""))
        with pytest.raises(ValueError):
            session.save_feedback(moment["pause_id"], "Late")
        with project_session(registry, "demo") as fresh:
            assert fresh.film("turn") == film
            assert not fresh.feedback
            with pytest.raises(ValueError):
                fresh.list_feedback("turn")


@pytest.mark.parametrize("replacement", [None, b"replacement"])
def test_replaced_media_cannot_receive_feedback(tmp_path, replacement):
    from hashlib import sha256

    from kinelab.film_cli import project_session

    registry = tmp_path / "projects.toml"
    registry.write_text(
        'schema="projects-v1"\n[projects.demo]\nroot="."\npolicy_version="v1"\ncapabilities=["motion","feedback"]\noperator="one"\nplays=["turn"]\n'
    )
    film = sample("turn").model_copy(update={"source_sha256": sha256(b"original").hexdigest()})
    (tmp_path / "turn.json").write_text(film.model_dump_json())
    path = tmp_path / "turn.mp4"
    path.write_bytes(b"original")
    with project_session(registry, "demo") as session:
        moment = session.pause("turn", film.review_ref, 15)
        if replacement is None:
            path.unlink()
        else:
            path.write_bytes(replacement)
        with pytest.raises(ValueError):
            session.save_feedback(moment["pause_id"], "Late")
        path.write_bytes(b"original")
        assert session.list_feedback("turn")["notes"] == []


def test_host_switch_revokes_live_operations(tmp_path):
    from kinelab.film_cli import FilmHost

    registry = tmp_path / "projects.toml"
    entries = ['schema="projects-v1"']
    for project in ("basketball", "dance"):
        root = tmp_path / project
        root.mkdir()
        entries.append(f"""
[projects.{project}]
root="{project}"
policy_version="v1"
operator="one"
capabilities=["motion","feedback"]
plays=["turn"]
""")
        data = sample("turn").model_dump(mode="json")
        data["events"]["window"]["project"] = project
        (root / "turn.json").write_text(json.dumps(data))
        (root / "turn.mp4").write_bytes(b"original")
    registry.write_text("\n".join(entries))
    with pytest.raises(PermissionError):
        FilmHost(registry, operator="two").switch("dance")

    host = FilmHost(registry, operator="one")

    def rejected(session, film, pause):
        for operation in (
            lambda: session.movie(film),
            lambda: session.list_feedback("turn"),
            lambda: session.save_feedback(pause, "stale"),
            lambda: session.pause("turn", film.review_ref, 15),
            session.current_pause,
        ):
            with pytest.raises((ValueError, PermissionError)):
                operation()

    with host.switch("basketball") as first:
        film = first.film("turn")
        pause = first.pause("turn", film.review_ref, 15)["pause_id"]
        first.save_feedback(pause, "first")
        with host.switch("dance") as second:
            rejected(first, film, pause)
            assert second.list_feedback("turn")["notes"] == []
            other = second.film("turn")
            assert second.movie(other) == b"original"
            next_pause = second.pause("turn", other.review_ref, 15)["pause_id"]
            with pytest.raises(PermissionError):
                host.switch("missing")
            rejected(second, other, next_pause)
        with host.switch("basketball") as fresh:
            with pytest.raises(ValueError):
                fresh.current_pause()
            assert len(fresh.list_feedback("turn")["notes"]) == 1
            current = fresh.pause("turn", film.review_ref, 15)["pause_id"]
            original = registry.read_text()
            movie = fresh.movie

            def revoke_during_read(film):
                content = movie(film)
                registry.write_text(original.replace(',"feedback"', ""))
                return content

            fresh.movie = revoke_during_read
            with pytest.raises(ValueError):
                fresh.save_feedback(current, "revoked")
            registry.write_text(original)
            rejected(fresh, film, current)
        with host.switch("basketball") as reopened:
            assert len(reopened.list_feedback("turn")["notes"]) == 1
