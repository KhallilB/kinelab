"""Resolve operator-approved roots for local use. Keep paths out of agent responses."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .pairing import Identifier
from .workspace import Key


class _Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project: Key
    capability: Key


class _Project(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    root: Annotated[str, Field(min_length=1)]
    policy_version: Identifier
    capabilities: list[Literal["coverage"]]


class _Registry(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["projects-v1"] = Field(alias="schema")
    projects: dict[Key, _Project]


@dataclass(frozen=True)
class Selection:
    project: str
    capability: str
    root: Path
    policy_version: str


def resolve_project(registry: Path, request: object) -> Selection:
    """Only the host supplies the trusted registry. Recheck it on every request."""
    try:
        selection = _Request.model_validate(request)
    except ValueError:
        raise ValueError("invalid_request") from None
    try:
        with registry.open("rb") as stream:
            config = _Registry.model_validate(tomllib.load(stream))
    except (OSError, ValueError, RecursionError):
        raise ValueError("invalid_registry") from None

    entry = config.projects.get(selection.project)
    if entry is None or selection.capability not in entry.capabilities:
        raise PermissionError("unavailable")
    try:
        root = (registry.parent / entry.root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise ValueError("invalid_root") from None
    return Selection(selection.project, selection.capability, root, entry.policy_version)
