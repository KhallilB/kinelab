import argparse
import json
import shutil
import textwrap
import tomllib
from pathlib import Path
from unicodedata import east_asian_width

from .feedback import next_step
from .pairing import Coverage, compare
from .workspace import Workspace


def line(message: str, *, wide: bool = False) -> None:
    width = shutil.get_terminal_size().columns
    if wide:
        width = max(1, width // 2)
    print(textwrap.fill(message, width=width))


def invalid_input(role: str, error: Exception, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"status": "invalid", "input": role}))
        return 2
    if isinstance(error, OSError):
        line(f"Can't open the {role} file.")
        advice = "Check the file path and read access."
    else:
        line(f"The {role} file is invalid.")
        advice = (
            "Check the TOML, workspace-v1 fields and review settings."
            if role == "workspace"
            else "Check the TOML and coverage-v1 fields."
        )
    line("Your files are unchanged.")
    line(advice)
    return 2


def show_workspace(path: Path, as_json: bool) -> int:
    try:
        with path.open("rb") as stream:
            view = Workspace.model_validate(tomllib.load(stream)).preview()
    except (OSError, ValueError, RecursionError) as error:
        return invalid_input("workspace", error, as_json)
    if as_json:
        print(json.dumps(view))
    else:
        line(f"Project: {view['project']} (preview only)")
        line("Sections: " + ", ".join(view["sections"]))
        line("Features: " + (", ".join(view["capabilities"]) or "none"))
        if not view["reviews"]:
            line("This project lists no reviews.")
        for review in view["reviews"]:
            label = review["label"]
            wide = any(east_asian_width(char) in {"W", "F", "A"} for char in label)
            line(f"Review: {label}", wide=wide)
            line(f"ID: {review['id']} (uses {review['capability']})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="kinelab",
        description="Preview a motion project or check which intervals you tested.",
    )
    commands = parser.add_subparsers(required=True, dest="command")
    check = commands.add_parser(
        "preflight",
        help="Check each run against the test plan",
        description="Compare the intervals, test group and hashes in three TOML files.",
    )
    roles = {
        "plan": "TOML file listing the intervals you planned to test",
        "baseline": "TOML file from the original run",
        "candidate": "TOML file from the new run",
    }
    for role, help_text in roles.items():
        check.add_argument(role, type=Path, help=help_text)
    workspace = commands.add_parser(
        "workspace",
        help="Preview a project's review topics",
        description="List the project's reviews without opening an animation or running a test.",
    )
    workspace.add_argument("description", metavar="file", type=Path, help="Project TOML file")
    for command in (check, workspace):
        command.add_argument("--json", action="store_true", help="Print the result as JSON")
    args = parser.parse_args()
    if args.command == "workspace":
        return show_workspace(args.description, args.json)

    inputs = {}
    for role in roles:
        try:
            with getattr(args, role).open("rb") as stream:
                inputs[role] = Coverage.model_validate(tomllib.load(stream))
        except (OSError, ValueError, RecursionError) as error:
            return invalid_input(role, error, args.json)

    result = compare(**inputs)
    if args.json:
        print(result.model_dump_json())
    else:
        line(f"Coverage {result.status} · Planned intervals: {result.expected}")
        for role in ("baseline", "candidate"):
            diff = getattr(result, role)
            line(f"{role.title()}: {diff.missing} missing, {diff.unexpected} extra")
            if diff.changed:
                line(f"Changed fields: {', '.join(diff.changed)}")
        if result.status == "blocked":
            line("Your files are unchanged.")
        line(next_step(result))
    return int(result.status == "blocked")
