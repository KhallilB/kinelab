"""Read approved fixed-rate motion exports from host-bound external storage."""

import os
import stat
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .motion_reference import MotionReference, VersionedKey
from .workspace import Key


class Artifact(
    BaseModel, revalidate_instances="always", strict=True, frozen=True, extra="forbid"
):
    """The export identifies the payload format. Frames are consecutive source ticks."""

    version: Literal["artifact-v1"]
    export: VersionedKey
    first: MotionReference
    frames: int = Field(gt=0)
    storage: Key
    path: str = Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


def _read(root: Path, path: str) -> bytes:
    if not root.is_absolute():
        raise ValueError("invalid_storage")
    *directories, file = path.split("/")
    with ExitStack() as stack:
        parent = None
        for part in (root, *directories):
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("invalid_asset")
            return stream.read()


def read_artifact(
    manifest: dict,
    *,
    roots: Mapping[str, Path],
    first: MotionReference,
    frames: int,
    export: str,
    approved: Callable[[str], bool] | None,
) -> bytes:
    """The host supplies expected playback metadata and a current manifest approval lookup."""
    artifact = Artifact.model_validate(manifest)
    first = MotionReference.model_validate(first)
    if type(frames) is not int:
        raise ValueError("incompatible_artifact")
    if (artifact.first, artifact.frames, artifact.export) != (first, frames, export):
        raise ValueError("incompatible_artifact")
    fingerprint = artifact.fingerprint()
    if not callable(approved) or approved(fingerprint) is not True:
        raise PermissionError("approval_required")
    try:
        data = _read(roots[artifact.storage], artifact.path)
    except (KeyError, OSError):
        raise ValueError("invalid_storage") from None
    if not data or sha256(data).hexdigest() != artifact.sha256:
        raise ValueError("invalid_asset")
    if approved(fingerprint) is not True:
        raise PermissionError("approval_required")
    return data
