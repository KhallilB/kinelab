import argparse
import json
import shutil
import sys
import textwrap
import tomllib
from functools import cache
from hashlib import sha256
from pathlib import Path, PurePosixPath
from stat import S_ISLNK, S_ISREG
from unicodedata import east_asian_width

from pydantic import TypeAdapter

from .admission import Admission, AdmissionError, Policy
from .csv_input import REAPPROVAL, preview_csv
from .feedback import next_step
from .ingest import ImportRequest
from .mapping import MappingError, replay_mapping
from .onboarding import _error as import_error
from .onboarding import guide_import
from .pairing import Comparison, Coverage, Digest, compare
from .projects import resolve_project
from .receipt import ReceiptError, parse_receipt, resolve_receipt
from .snapshot import SnapshotError
from .summary import comparison_summary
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


_CSV_LIMIT = 8 * 1024 * 1024
_POLICY_LIMIT = 1024 * 1024
_POLICY = TypeAdapter(Policy)


class _InputTooLarge(Exception):
    pass


def _policy_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    for name in ("purposes", "participants"):
        if name in fields:
            values = fields[name]
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError
            if len(set(values)) != len(values):
                raise ValueError
    return fields


def _configuration(path: Path, limit: int = _POLICY_LIMIT) -> bytes:
    if not S_ISREG(path.lstat().st_mode):
        raise ValueError
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError
    return data


def _csv_policy(path: Path, *, project: str | None = None) -> Policy:
    data = _configuration(path)
    # Check duplicates before the typed parser collapses keys and sets.
    fields = json.loads(data.decode("utf-8"), object_pairs_hook=_policy_fields)
    if project is not None:
        if not isinstance(fields, dict) or fields.pop("project", None) != project:
            raise ValueError
        data = json.dumps(fields).encode()
    policy = _POLICY.validate_json(data)
    if any(source.parents for source in policy.sources):
        raise ValueError
    return policy


def _mapped_preview(args: argparse.Namespace, data: bytes) -> dict:
    if args.profile is None or args.profile_sha256 is None:
        raise MappingError("missing_mapping")
    try:
        profile = _configuration(args.profile)
    except (ValueError, OSError):
        raise MappingError("unavailable_mapping") from None
    table = replay_mapping(profile, data, expected_sha256=args.profile_sha256)
    count = len(table.rows)
    unit = table.rows[0].unit
    rows = "row" if count == 1 else "rows"
    step = "Check the mapped unit and timebase before import."
    return {
        "status": "preview",
        "code": "mapping_preview",
        "profile_sha256": table.mapping_sha256,
        "schema_sha256": table.schema_sha256,
        "rows": count,
        "unit": unit,
        "next_step": step,
        "message": f"Mapped {count} {rows} to {unit} and seconds. Nothing was saved. {step}",
    }


def _mapping_error(error: MappingError) -> dict:
    code = str(error)
    where = f" at row {error.row}" if error.row is not None else ""
    if error.field:
        where += f", {error.field}"
    step = {
        "missing_mapping": "Supply both the profile and its approved digest.",
        "unavailable_mapping": "Check the profile file, read access and 1 MiB limit.",
        "stale_mapping": "Restore the approved profile or have the new mapping reviewed.",
        "invalid_mapping": "Check the column names, timebase and unit conversion.",
        "invalid_encoding": "Export the file as UTF-8.",
        "schema_changed": "Review the new column names before reusing this mapping.",
        "unit_mismatch": "Check the recorded unit against the approved mapping.",
        "duplicate_measurement": "Check for repeated measurements at the same time.",
    }.get(code, "Check the CSV fields and quoting against the approved profile.")
    if error.row is not None:
        step = f"{step} {REAPPROVAL}"
    return {
        "status": "invalid",
        "code": code,
        "row": error.row,
        "field": error.field,
        "next_step": step,
        "message": f"Mapping stopped{where}. Nothing was saved. {step}",
    }


def _csv_command(args: argparse.Namespace) -> int:
    @cache
    def snapshot() -> tuple[bytes, str]:
        stream = getattr(sys.stdin, "buffer", None)
        if stream is None:
            raise OSError
        data = stream.read(_CSV_LIMIT + 1)
        if len(data) > _CSV_LIMIT:
            raise _InputTooLarge
        return data, sha256(data).hexdigest()

    gate = Admission(lambda: _csv_policy(args.policy), lambda _: snapshot()[1])
    try:
        inventory = gate.approve((args.source,), "preview", args.split)
        if args.profile is None and args.profile_sha256 is None:
            result = preview_csv(gate, inventory, lambda _: snapshot()[0])
        else:
            (data,) = gate.use(inventory, lambda _: snapshot()[0])
            result = _mapped_preview(args, data)
    except MappingError as error:
        result = _mapping_error(error)
    except (AdmissionError, _InputTooLarge) as error:
        code = "input_too_large" if isinstance(error, _InputTooLarge) else str(error)
        step = {
            "input_too_large": "Use an approved CSV of at most 8 MiB.",
            "unavailable_policy": "Check the trusted JSON catalog, its 1 MiB limit and parentless sources.",
            "unavailable_input": "Redirect a readable approved CSV into this command.",
            "stale_input": f"The CSV differs from the approved file. {REAPPROVAL}",
            "stale_policy": "Check the current approval before trying again.",
        }.get(code, "Check the source, split and preview permission with the operator.")
        result = {
            "status": "invalid",
            "code": code,
            "next_step": step,
            "message": f"CSV preview stopped. Nothing was saved. {step}",
        }
    if args.json:
        print(json.dumps(result))
    else:
        line(result["message"])
    return 0 if result["status"] == "preview" else 2


def _ingest(args: argparse.Namespace) -> dict:
    inputs = (
        args.file,
        args.source,
        args.profile,
        args.mapping,
        args.policy,
        args.project,
        args.split,
    )
    if args.demo:
        if any(value is not None for value in inputs):
            return import_error("invalid_request")
        return guide_import(demo=True, store=args.store, apply=args.apply)
    if not all(inputs):
        return import_error("invalid_request")
    try:
        request = ImportRequest(
            project=args.project, source_id=args.source, mapping_id=args.mapping
        )
    except ValueError:
        return import_error("invalid_request")

    def read(name: str) -> bytes:
        if name == request.source_id:
            return _configuration(args.file, _CSV_LIMIT)
        if name == request.mapping_id:
            return _configuration(args.profile)
        raise KeyError

    return guide_import(
        store=args.store,
        apply=args.apply,
        request=request,
        approved_project=args.project,
        split=args.split,
        current_policy=lambda: _csv_policy(args.policy, project=request.project),
        read=read,
    )


def _coverage_lines(result: Comparison) -> None:
    line(f"Coverage {result.status} · Planned intervals: {result.expected}")
    for role in ("baseline", "candidate"):
        diff = getattr(result, role)
        line(f"{role.title()}: {diff.missing} missing, {diff.unexpected} extra")
        if diff.changed:
            line(f"Changed fields: {', '.join(diff.changed)}")


def _summary_command(args: argparse.Namespace) -> int:
    result = comparison_summary(args.catalog, args.alias)
    if args.json:
        print(result.model_dump_json(by_alias=True, exclude_none=True))
    else:
        if result.coverage is not None:
            _coverage_lines(result.coverage)
        else:
            line(f"Comparison {result.status}")
        line(result.code)
        line(result.next_step)
    if result.status == "matched":
        return 0
    return 1 if result.status in ("blocked", "stale") else 2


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
    csv = commands.add_parser(
        "preview-csv",
        help="Preview an approved CSV from standard input",
        description="Redirect an approved CSV into this command. Use only a trusted operator catalog.",
        allow_abbrev=False,
    )
    csv.add_argument("--policy", required=True, type=Path, help="Trusted JSON source catalog")
    csv.add_argument("--source", required=True, help="Approved source ID")
    csv.add_argument("--profile", type=Path, help="Reviewed column and unit mapping")
    csv.add_argument("--profile-sha256", help="Separately approved digest of the mapping")
    csv.add_argument("--split", required=True, help="Approved split")
    summary = commands.add_parser(
        "summary", help="Check coverage for two pinned runs", allow_abbrev=False
    )
    summary.add_argument("alias", help="Comparison name from the approved catalog")
    summary.add_argument(
        "--catalog", required=True, type=Path, help="Trusted comparison catalog"
    )
    ingest = commands.add_parser(
        "ingest", help="Preview an import. Try kinelab ingest --demo", allow_abbrev=False
    )
    ingest.add_argument("file", nargs="?", type=Path, help="Approved CSV file")
    ingest.add_argument("--demo", action="store_true", help="Try two sample rows offline")
    ingest.add_argument("--project", help="Approved project ID")
    ingest.add_argument("--source", help="CSV ID in the catalog")
    ingest.add_argument("--mapping", help="Mapping ID in the catalog")
    ingest.add_argument("--profile", type=Path, help="Approved mapping file")
    ingest.add_argument("--policy", type=Path, help="Trusted import catalog for the project")
    ingest.add_argument("--split", help="Approved split")
    ingest.add_argument(
        "--store",
        type=Path,
        default=Path("."),
        help="Receipt folder (default is the current folder)",
    )
    ingest.add_argument(
        "--apply", metavar="DIGEST", help="Save the preview identified by this digest"
    )
    for command in (check, workspace, verify, csv, summary, ingest):
        command.add_argument("--json", action="store_true", help="Print the result as JSON")
    film = commands.add_parser("film", help="Review an approved film")
    film.add_argument("registry", type=Path)
    film.add_argument("project")
    film.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command == "film":
        from .film_cli import run_project

        return run_project(args.registry, args.project, args.arguments)
    if args.command == "ingest":
        result = _ingest(args)
        if args.json:
            print(json.dumps(result))
        elif command_line := result.get("command"):
            line(result["message"].removesuffix(command_line).rstrip())
            print(command_line)
        else:
            print(
                textwrap.fill(
                    result["message"],
                    width=shutil.get_terminal_size().columns,
                    break_long_words=False,
                    break_on_hyphens=False,
                )
            )
        return 0 if result["status"] in ("preview", "saved") else 2
    if args.command == "summary":
        return _summary_command(args)
    if args.command == "preview-csv":
        return _csv_command(args)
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
        _coverage_lines(result)
        if result.status == "blocked":
            line("Your files are unchanged.")
        line(next_step(result))
    return int(result.status == "blocked")
