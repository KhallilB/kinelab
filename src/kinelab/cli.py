import argparse
import json
import shutil
import textwrap
import tomllib
from pathlib import Path

from .feedback import next_step
from .pairing import Coverage, compare
from .workspace import Workspace


def show_workspace(path: Path, as_json: bool) -> int:
    try:
        with path.open("rb") as stream:
            view = Workspace.model_validate(tomllib.load(stream)).preview()
    except (OSError, ValueError, RecursionError):
        print(
            json.dumps({"status": "invalid", "input": "workspace"})
            if as_json
            else "Can't open this workspace. Check the file, version and review settings."
        )
        return 2
    if as_json:
        print(json.dumps(view))
    else:
        print(f"Project {view['project']} · Preview only. You can’t run tasks here.")
        print("Available views ·", ", ".join(view["sections"]))
        print("Project features ·", ", ".join(view["capabilities"]) or "none")
        for review in view["reviews"]:
            print(f"{review['label']} · {review['id']} · {review['capability']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="kinelab")
    commands = parser.add_subparsers(required=True, dest="command")
    check = commands.add_parser(
        "preflight", help="Check whether both runs include the planned time intervals"
    )
    roles = ("plan", "baseline", "candidate")
    for role in roles:
        check.add_argument(role, type=Path, help=f"{role} coverage TOML")
    check.add_argument("--json", action="store_true", help="Print the result as JSON")
    workspace = commands.add_parser(
        "workspace", help="See the reviews available in a local project file"
    )
    workspace.add_argument("description", type=Path)
    workspace.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.command == "workspace":
        return show_workspace(args.description, args.json)

    width = shutil.get_terminal_size().columns

    def line(message: str) -> None:
        print(textwrap.fill(message, width=width))

    inputs = {}
    for role in roles:
        try:
            with getattr(args, role).open("rb") as stream:
                inputs[role] = Coverage.model_validate(tomllib.load(stream))
        except (OSError, ValueError, RecursionError) as error:
            if args.json:
                print(json.dumps({"status": "invalid", "input": role}))
            else:
                if isinstance(error, OSError):
                    line(f"Can't open the {role} file.")
                    advice = "Check the file path and read access."
                else:
                    line(f"The {role} file is invalid.")
                    advice = "Check the TOML and coverage-v1 fields."
                line("Your files are unchanged.")
                line(advice)
            return 2

    result = compare(**inputs)
    if args.json:
        print(result.model_dump_json())
    else:
        line(f"Coverage {result.status} · {result.expected} planned windows")
        for role in ("baseline", "candidate"):
            diff = getattr(result, role)
            line(f"{role.title()}: {diff.missing} missing, {diff.unexpected} extra")
            if diff.changed:
                line(f"Changed fields: {', '.join(diff.changed)}")
        if result.status == "blocked":
            line("Your files are unchanged.")
        line(next_step(result))
    return int(result.status == "blocked")
