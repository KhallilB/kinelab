"""Resolve operator-approved roots for local use. Keep paths out of agent responses."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .motion_reference import VersionedKey
from .pairing import Identifier
from .workspace import DisplayLabel, Key


class _Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project: Key
    capability: Key


class Terminology(BaseModel, strict=True, frozen=True, extra="forbid"):
    segment: DisplayLabel


class Extensions(BaseModel, strict=True, frozen=True, extra="forbid"):
    terminology: Terminology
    rig: VersionedKey
    taxonomy: VersionedKey
    annotations: VersionedKey
    providers: Annotated[tuple[VersionedKey, ...], Field(strict=False)]
    metrics: Annotated[tuple[VersionedKey, ...], Field(strict=False)]
    export: VersionedKey


class _Project(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    extensions: Extensions | None = None
    root: Annotated[str, Field(min_length=1)]
    policy_version: Identifier
    capabilities: list[Literal["coverage", "motion", "feedback"]]
    operator: Key | None = None
    plays: list[Key] = Field(default_factory=list)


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
    operator: str | None = None
    plays: tuple[str, ...] = ()
    feedback_allowed: bool = False
    extensions: Extensions | None = None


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
    return Selection(
        selection.project,
        selection.capability,
        root,
        entry.policy_version,
        entry.operator,
        tuple(entry.plays),
        "feedback" in entry.capabilities,
        entry.extensions,
    )


@dataclass(frozen=True)
class ProviderGrant:
    selection: Selection
    providers: frozenset[str]


class ProjectSession:
    """One host operator and one active selection per connection."""

    def __init__(self, registry: Path, *, operator: str):
        self._lock = RLock()
        self._registry = registry
        self._operator = operator
        self._active: Selection | None = None

    def switch(self, request: object) -> Selection:
        with self._lock:
            self._active = None
            selected = resolve_project(self._registry, request)
            if not selected.operator or selected.operator != self._operator:
                raise PermissionError("unavailable")
            self._active = selected
            return selected

    def current(self, selected: Selection) -> Selection:
        with self._lock:
            if selected is None or selected is not self._active:
                raise PermissionError("unavailable")
            self._active = None
            current = resolve_project(
                self._registry, {"project": selected.project, "capability": selected.capability}
            )
            if current != selected:
                raise PermissionError("unavailable")
            self._active = selected
            return current

    def provider(
        self, selected: Selection, name: str, *, approved: ProviderGrant | None
    ) -> Path:
        """The host supplies current grants for this operation, never a client payload."""
        with self._lock:
            current = self.current(selected)
            if (
                not current.extensions
                or name not in current.extensions.providers
                or approved is None
                or approved.selection is not selected
                or name not in approved.providers
            ):
                self._active = None
                raise PermissionError("unavailable")
            return current.root
