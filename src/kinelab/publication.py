"""Commit complete receipts on stable, operator-approved local storage."""

import os
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter, ValidationError

from .pairing import Identifier
from .receipt import _RunReceipt, parse_receipt, resolve_receipt
from .workspace import Key

_PROJECT = TypeAdapter(Key)
_RUN_ID = TypeAdapter(Identifier)


class PublicationError(ValueError):
    """A receipt could not be published or reopened."""


def _project_directory(store: Path, approved_project: str) -> Path:
    try:
        key = _PROJECT.validate_python(approved_project, strict=True)
    except ValidationError:
        raise PublicationError("invalid_project") from None
    return store / key


def _receipt_path(directory: Path, run_id: str) -> Path:
    try:
        identity = _RUN_ID.validate_python(run_id, strict=True)
    except ValidationError:
        raise PublicationError("invalid_run_id") from None
    # Preserve case-sensitive IDs on case-insensitive volumes.
    return directory / f"{sha256(identity.encode('ascii')).hexdigest()}.json"


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def publish_receipt(
    source: bytes | str, project_root: Path, store: Path, *, approved_project: str
) -> Path:
    """Verify evidence and commit the receipt under an unused project/run ID."""
    if os.name != "posix":
        raise PublicationError("store_unavailable")
    directory = _project_directory(store, approved_project)
    receipt = parse_receipt(source)
    resolve_receipt(receipt, project_root, approved_project=approved_project)
    destination = _receipt_path(directory, receipt.run_id)
    return _publish(
        destination, receipt.model_dump_json().encode("utf-8"), conflict="run_exists"
    )


def _publish(destination: Path, payload: bytes, *, conflict: str) -> Path:
    if os.name != "posix":
        raise PublicationError("store_unavailable")
    directory = destination.parent
    linked = False
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        if not S_ISDIR(directory.lstat().st_mode):
            raise PublicationError("store_unavailable")
        with TemporaryDirectory(prefix=".staging-", dir=directory) as staging:
            pending = Path(staging) / "receipt.json"
            with pending.open("wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(pending, destination)
            except FileExistsError:
                raise PublicationError(conflict) from None
            linked = True
        _sync_directory(directory)
        _sync_directory(directory.parent)
    except OSError:
        code = "publication_unconfirmed" if linked else "store_unavailable"
        raise PublicationError(code) from None
    return destination


def open_receipt(store: Path, run_id: str, *, approved_project: str) -> _RunReceipt:
    """Read the committed receipt for the approved project and exact run ID."""
    directory = _project_directory(store, approved_project)
    path = _receipt_path(directory, run_id)
    try:
        if not S_ISDIR(directory.lstat().st_mode) or not S_ISREG(path.lstat().st_mode):
            raise PublicationError("run_unavailable")
        source = path.read_bytes()
    except OSError:
        raise PublicationError("run_unavailable") from None
    receipt = parse_receipt(source)
    if receipt.project != approved_project:
        raise PublicationError("project_mismatch")
    if receipt.run_id != run_id:
        raise PublicationError("run_mismatch")
    return receipt
