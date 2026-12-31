"""Preview and explicitly confirm an import using host-approved inputs."""

import tomllib
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from pydantic import ValidationError

from .admission import Admission, AdmissionError, Policy, Source
from .ingest import ImportRequest, _receipt_payload, preview_import, publish_import
from .mapping import MappingError, MappingProfile
from .publication import PublicationError

_DEMO_CSV = b'clip,metric,frame,length,unit\n"001",stride,4,75,cm\n1,stride,6,20,cm\n'
_DEMO_PROFILE = b"""schema = "mapping-v1"
source_unit = "cm"
target_unit = "m"
conversion = "cm_to_m"
timebase = {numerator = 1, denominator = 60}
[columns]
interval_id = "clip"
metric_id = "metric"
tick = "frame"
value = "length"
unit = "unit"
"""


def guide_import(
    *,
    store: Path,
    apply: str | None = None,
    reconcile: bool = False,
    demo: bool = False,
    request: ImportRequest | None = None,
    approved_project: str | None = None,
    split: str | None = None,
    current_policy: Callable[[], Policy] | None = None,
    read: Callable[[str], bytes] | None = None,
) -> dict:
    if demo:
        if any(
            item is not None
            for item in (request, approved_project, split, current_policy, read)
        ):
            return _error("invalid_request")
        files = {"motion": _DEMO_CSV, "profile": _DEMO_PROFILE}
        actors = frozenset({"synthetic"})
        policy = Policy(
            "demo-v1",
            actors,
            tuple(
                Source(key, sha256(data).hexdigest(), frozenset({"import"}), actors, "demo", ())
                for key, data in files.items()
            ),
        )
        request = ImportRequest(project="demo", source_id="motion", mapping_id="profile")
        approved_project = split = "demo"
        read = files.__getitem__

        def current_policy():
            return policy

    if not request or not split or not current_policy or not read:
        return _error("invalid_request")
    if request.project != approved_project:
        return _error("project_mismatch")

    profile = b""

    def capture(name: str) -> bytes:
        nonlocal profile
        try:
            data = read(name)
        except Exception:  # noqa: BLE001
            raise OSError from None
        if type(data) is not bytes:
            raise OSError
        if name == request.mapping_id:
            profile = data
        return data

    def load() -> Policy:
        try:
            return current_policy()
        except Exception:  # noqa: BLE001
            raise OSError from None

    gate = Admission(load, lambda key: sha256(capture(key)).hexdigest())
    try:
        inventory = gate.approve((request.source_id, request.mapping_id), "import", split)
        receipt = preview_import(
            request, gate, inventory, capture, approved_project=approved_project
        )
        payload = _receipt_payload(receipt)
        token = sha256(payload).hexdigest()
        mapping = MappingProfile.model_validate(tomllib.loads(profile.decode("utf-8")))
        try:
            str(mapping.timebase.numerator)
            str(mapping.timebase.denominator)
        except ValueError:
            return _error("invalid_timebase")
        code = "import_preview"
        if apply is not None:
            if apply != token:
                return _error("stale_preview")
            if reconcile:
                if not _matches(store, approved_project, token, payload):
                    return _error("import_conflict")
                return _success("already_saved", token, mapping, len(receipt.rows), demo, store)
            try:
                publish_import(
                    request,
                    receipt,
                    gate,
                    inventory,
                    capture,
                    store,
                    approved_project=approved_project,
                )
                code = "import_saved"
            except PublicationError as error:
                if str(error) != "import_exists":
                    raise
                if not _matches(store, approved_project, token, payload):
                    return _error("import_conflict")
                code = "already_saved"
    except MappingError as error:
        code = _profile_error(profile) if str(error) == "invalid_mapping" else str(error)
        return _error(code, error.row, error.field)
    except (PublicationError, AdmissionError) as error:
        return _error(str(error))
    except (ValueError, RecursionError):
        return _error("invalid_request")

    return _success(code, token, mapping, len(receipt.rows), demo, store)


def _success(
    code: str, token: str, mapping: MappingProfile, count: int, demo: bool, store: Path
) -> dict:
    clock = mapping.timebase
    summary = (
        f"{count} {'row' if count == 1 else 'rows'}. "
        f"Units from {mapping.source_unit} to {mapping.target_unit}. "
        f"Timebase {clock.numerator}/{clock.denominator} seconds per tick."
    )
    command = None
    if code == "import_preview":
        status = "preview"
        message = f"Import preview. {summary} Nothing was saved."
        if demo and store in (Path("."), Path.cwd()):
            command = f"kinelab ingest --demo --apply {token}"
            step = f"To save, run {command}"
        elif demo:
            step = f"To save, repeat the demo with the same --store and add --apply {token}"
        else:
            step = f"To save, repeat the command with --apply {token}"
    else:
        status = "saved"
        message = (
            "Import already saved." if code == "already_saved" else "Import saved."
        ) + f" {summary}"
        step = f"Keep the import ID for review. {token}"
    return {
        "status": status,
        "code": code,
        "message": f"{message} {step}",
        "next_step": step,
        "preview_sha256": token,
        "command": command,
        "rows": count,
        "source_unit": mapping.source_unit,
        "target_unit": mapping.target_unit,
        "timebase": clock.model_dump(),
    }


def _matches(store: Path, project: str, token: str, payload: bytes) -> bool:
    directory = store / f".imports-{project}"
    path = directory / f"{token}.json"
    try:
        if not S_ISDIR(directory.lstat().st_mode) or not S_ISREG(path.lstat().st_mode):
            return False
        with path.open("rb") as stream:
            return stream.read(len(payload) + 1) == payload
    except OSError:
        return False


def _profile_error(profile: bytes) -> str:
    try:
        MappingProfile.model_validate(tomllib.loads(profile.decode("utf-8")))
    except ValidationError as error:
        for issue in error.errors(include_input=False):
            if "timebase" in issue["loc"]:
                return "invalid_timebase"
            if set(issue["loc"]) & {"unit", "source_unit", "target_unit"}:
                return "missing_unit"
    except (ValueError, RecursionError):
        pass
    return "invalid_mapping"


def _error(code: str, row: int | None = None, field: str | None = None) -> dict:
    step = {
        "invalid_request": "Use --demo alone or supply the complete approved input settings.",
        "stale_preview": "Preview the current inputs again without --apply.",
        "stale_import": "Preview the current inputs again without --apply.",
        "stale_input": "Ask the operator to approve the changed inputs before previewing again.",
        "invalid_timebase": "Ask the operator to approve a timebase in seconds per tick with a positive integer numerator and denominator.",
        "missing_unit": "Have the operator approve a profile with explicit source and target units and a unit column.",
        "unit_mismatch": "Have the operator confirm the recorded unit and approve a corrected CSV.",
        "invalid_mapping": "Ask the operator for an approved mapping-v1 profile.",
        "schema_changed": "Ask the operator to approve a CSV with all mapped columns, including the unit column.",
        "duplicate_measurement": "Have the operator approve a CSV with one measurement per interval, metric and time.",
        "publication_unconfirmed": "Repeat the same confirmation to check the saved import.",
        "import_conflict": "Have the operator inspect the existing receipt before retrying.",
        "store_unavailable": "Check write access to the approved store.",
        "unavailable_input": "Check read access to both approved files.",
    }.get(code)
    if not step:
        step = (
            "Have the operator correct and approve the indicated CSV record."
            if row
            else "Ask the operator to check import approval for the project and both inputs."
        )
    where = f" at row {row}" if row else ""
    if field:
        where += f", {field}"
    message = (
        "The save could not be confirmed."
        if code == "publication_unconfirmed"
        else f"Import stopped{where}. Nothing new was saved."
    )
    return {
        "status": "invalid",
        "code": code,
        "message": f"{message} {step}",
        "next_step": step,
        "row": row,
        "field": field,
    }
