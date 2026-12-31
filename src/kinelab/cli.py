import argparse
import json
import tomllib
from pathlib import Path

from .pairing import Comparison, Coverage, compare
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


def next_step(result: Comparison) -> str:
    if result.status == "matched":
        return "The lists match. Verify the source files before comparing scores."
    if result.baseline.missing or result.candidate.missing:
        return "Restore the missing intervals or rerun the incomplete test."
    return "Check the extra intervals and changed fields against the original plan."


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

    inputs = {}
    for role in roles:
        try:
            with getattr(args, role).open("rb") as stream:
                inputs[role] = Coverage.model_validate(tomllib.load(stream))
        except (OSError, ValueError, RecursionError):
            if args.json:
                print(json.dumps({"status": "invalid", "input": role}))
            else:
                print(
                    f"Can't read the {role}. Check file access and the coverage-v1 TOML fields."
                )
            return 2

    result = compare(**inputs)
    if args.json:
        print(result.model_dump_json())
    else:
        print(f"Coverage {result.status} · {result.expected} planned windows")
        for role in ("baseline", "candidate"):
            diff = getattr(result, role)
            changed = ", ".join(diff.changed) or "none"
            print(
                f"  {role}: {diff.missing} missing, {diff.unexpected} extra, changed: {changed}"
            )
        print(next_step(result))
    return int(result.status == "blocked")
