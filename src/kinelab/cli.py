import argparse
import json
import shutil
import textwrap
import tomllib
from hashlib import sha256
from pathlib import Path, PurePosixPath
from stat import S_ISLNK, S_ISREG
from unicodedata import east_asian_width

from pydantic import TypeAdapter

from .feedback import next_step
from .pairing import Coverage, Digest, compare
from .projects import resolve_project
from .receipt import ReceiptError, parse_receipt, resolve_receipt
from .snapshot import SnapshotError
from .workspace import Workspace

_DIGEST = TypeAdapter(Digest)
_VERIFY_RESULTS = {
    "digest_matched": ("verified", "Receipt verified.", ""),
    "external_digest_missing": (
        "self_consistent",
        "Receipt and referenced files agree.",
        "Supply a separately saved SHA-256 digest to verify the receipt.",
    ),
    "receipt_digest_mismatch": (
        "stale",
        "The receipt differs from the saved digest.",
        "Restore the original receipt from a trusted copy and retry with the saved digest.",
    ),
    "artifact_changed": (
        "stale",
        "A referenced file changed.",
        "Restore the original file from a trusted copy, then retry.",
    ),
    "receipt_unavailable": (
        "incomplete",
        "The completed receipt is unavailable.",
        "Check read access and select a completed receipt.",
    ),
    "artifact_unavailable": (
        "incomplete",
        "A referenced file is unavailable.",
        "Check read access or restore the original file, then retry.",
    ),
    "invalid_receipt_path": (
        "invalid",
        "The receipt path is invalid.",
        "Use a relative path to a regular file inside the approved project folder.",
    ),
    "invalid_receipt": (
        "invalid",
        "The receipt or its evidence is invalid.",
        "Recover the complete receipt and evidence for the approved project, then retry.",
    ),
    "invalid_digest": (
        "invalid",
        "The saved digest is invalid.",
        "Supply the separately saved SHA-256 digest as 64 lowercase hexadecimal characters.",
    ),
    "project_unavailable": (
        "invalid",
        "The approved project is unavailable.",
        "Check the operator's registry and select an approved project with coverage access.",
    ),
}
_VERIFY_EXIT_CODES = {
    "verified": 0,
    "self_consistent": 1,
    "stale": 1,
    "incomplete": 2,
    "invalid": 2,
}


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


def _read_saved_receipt(root: Path, path: str) -> bytes:
    name = PurePosixPath(path)
    if not name.parts or name.is_absolute() or ".." in name.parts or str(name) != path:
        raise ReceiptError("invalid_receipt_path")
    if any(char in path for char in ("\\", ":", "\x00")):
        raise ReceiptError("invalid_receipt_path")
    if any(part.casefold().startswith(".staging-") for part in name.parts):
        raise FileNotFoundError
    for part in name.parts:
        root /= part
        mode = root.lstat().st_mode
        if S_ISLNK(mode):
            raise ReceiptError("invalid_receipt_path")
    if not S_ISREG(mode):
        raise ReceiptError("invalid_receipt_path")
    return root.read_bytes()


def _verify_code(args: argparse.Namespace) -> str:
    try:
        selected = resolve_project(
            args.registry, {"project": args.project, "capability": "coverage"}
        )
    except (ValueError, PermissionError):
        return "project_unavailable"
    if args.sha256 is not None:
        try:
            _DIGEST.validate_python(args.sha256)
        except ValueError:
            return "invalid_digest"
    try:
        data = _read_saved_receipt(selected.root, args.receipt)
    except ReceiptError:
        return "invalid_receipt_path"
    except OSError:
        return "receipt_unavailable"
    if args.sha256 is not None and sha256(data).hexdigest() != args.sha256:
        return "receipt_digest_mismatch"
    try:
        receipt = parse_receipt(data)
        resolve_receipt(receipt, selected.root, approved_project=selected.project)
    except ReceiptError:
        return "invalid_receipt"
    except SnapshotError as error:
        return {
            "stale_input": "artifact_changed",
            "invalid_path": "invalid_receipt",
        }.get(str(error), "artifact_unavailable")
    return "digest_matched" if args.sha256 is not None else "external_digest_missing"


def _verify_command(args: argparse.Namespace) -> int:
    code = _verify_code(args)
    status, message, recovery = _VERIFY_RESULTS[code]
    if args.json:
        print(json.dumps({"schema": "receipt-verification-v1", "status": status, "code": code}))
    else:
        line(message)
        if recovery:
            line(recovery)
    return _VERIFY_EXIT_CODES[status]


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="kinelab",
        description="Preview a motion project, check coverage or verify a receipt.",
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
    verify = commands.add_parser(
        "verify", help="Verify a saved receipt and its referenced files"
    )
    verify.add_argument("receipt", help="Receipt path relative to the approved project folder")
    verify.add_argument(
        "--registry", required=True, type=Path, help="Operator's project registry"
    )
    verify.add_argument("--project", required=True, help="Approved project ID")
    verify.add_argument(
        "--sha256", help="Separately saved receipt digest in lowercase hexadecimal"
    )
    for command in (check, workspace, verify):
        command.add_argument("--json", action="store_true", help="Print the result as JSON")
    args = parser.parse_args()
    if args.command == "workspace":
        return show_workspace(args.description, args.json)
    if args.command == "verify":
        return _verify_command(args)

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
