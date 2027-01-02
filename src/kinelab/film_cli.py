"""Terminal commands for a host-approved FilmSession."""

import argparse
import json

from .film_session import FilmSession, require
from .films.host import FilmHost, project_session

__all__ = ["FilmHost", "film_main", "project_session", "run_project"]


def film_main(session: FilmSession, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="kinelab film")
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "open", "watch", "pause", "cite", "current", "notes", "save"):
        command = commands.add_parser(name)
        command.add_argument("--json", action="store_true")
        if name in ("open", "watch", "pause", "cite", "notes"):
            command.add_argument("play_id", choices=session.plays)
        if name in ("pause", "cite"):
            command.add_argument("review_ref")
            command.add_argument("frame", type=int)
        if name == "watch":
            command.add_argument("--review-ref")
            command.add_argument("--frame", type=int)
        if name == "save":
            command.add_argument("pause_id")
            command.add_argument("observation")
            command.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    try:
        match args.action:
            case "list":
                result = {
                    "status": "ready",
                    "project": session.project,
                    "plays": [key for key in session.plays if session.reader.load(key)],
                }
            case "open":
                session.film(args.play_id)
                result = session.reader.open_play(args.play_id)
                result.pop("viewer", None)
            case "watch":
                result = session.watch_play(args.play_id, args.frame, args.review_ref)
            case "pause":
                result = session.pause(args.play_id, args.review_ref, args.frame)
            case "cite":
                session.film(args.play_id)
                session.reader.open_play(args.play_id, args.review_ref)
                result = session.reader.cite_moment(args.review_ref, args.frame)
            case "current":
                result = session.current_pause()
            case "notes":
                result = session.list_feedback(args.play_id)
            case "save":
                require(args.confirm)
                result = session.save_feedback(args.pause_id, args.observation)
    except Exception:  # noqa: BLE001
        result = session.reader.clear()
        if args.action == "save":
            result["next"] = (
                "Check saved notes and the current pause before confirming with --confirm."
            )
    print(
        json.dumps(result)
        if args.json
        else "\n".join(f"{key}: {value}" for key, value in result.items()),
        flush=True,
    )
    return 0 if result["status"] == "ready" else 1


def run_project(registry, project, arguments):
    try:
        session = project_session(registry, project)
    except Exception:  # noqa: BLE001
        result = {"status": "unavailable", "next": "Check the approved project and operator."}
        print(json.dumps(result) if "--json" in arguments else result["next"])
        return 1
    code = film_main(session, arguments)
    if session.server:
        with session:
            try:
                session.worker.join()
            except KeyboardInterrupt:
                pass
    return code
