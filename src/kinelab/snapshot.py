import hashlib
import os
from pathlib import Path, PurePosixPath
from stat import S_ISREG

from pydantic import BaseModel, Field

from .pairing import Digest


class Snapshot(BaseModel, extra="forbid", frozen=True, strict=True):
    path: str
    size: int = Field(ge=0)
    sha256: Digest


class SnapshotError(ValueError):
    """A file cannot be used as evidence for this run."""


def capture(root: Path, path: str) -> Snapshot:
    """Read a regular file under the approved root on a stable local filesystem."""
    name = PurePosixPath(path)
    if not name.parts or name.is_absolute() or ".." in name.parts or str(name) != path:
        raise SnapshotError("invalid_path")
    if "\\" in path or ":" in path or "\x00" in path:
        raise SnapshotError("invalid_path")
    try:
        base = root.resolve(strict=True)
        source = base / name
        if source.resolve(strict=True) != source:
            raise SnapshotError("invalid_path")
        # resolve() can preserve an alias on a case-insensitive volume.
        parent = base
        for part in name.parts:
            with os.scandir(parent) as entries:
                if not any(entry.name == part for entry in entries):
                    raise SnapshotError("invalid_path")
            parent /= part
        metadata = source.stat()
        if not S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise SnapshotError("invalid_path")
        with source.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError):
        raise SnapshotError("unavailable_input") from None
    return Snapshot(path=path, size=size, sha256=digest)


def verify(root: Path, expected: Snapshot) -> None:
    if capture(root, expected.path) != expected:
        raise SnapshotError("stale_input")
