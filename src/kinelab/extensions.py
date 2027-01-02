"""Trusted in-process providers. The host owns the interpreter and every package pin."""

from dataclasses import dataclass
from importlib.metadata import entry_points

from .projects import ProjectSession, ProviderGrant, Selection


@dataclass(frozen=True)
class TrustedPlugin:
    distribution: str
    version: str
    target: str


def run_provider(
    session: ProjectSession,
    selected: Selection,
    name: str,
    *,
    approved: ProviderGrant | None,
    trusted: TrustedPlugin | None = None,
) -> object:
    """Invoke one <capability>.<provider> entry point with the active Selection."""
    if not trusted or not all((trusted.distribution, trusted.version, trusted.target)):
        raise PermissionError("unavailable")
    session.provider(selected, name, approved=approved)
    points = entry_points(group="kinelab.projects.v1", name=f"{selected.capability}.{name}")
    if len(points) != 1:
        raise PermissionError("unavailable")
    (point,) = points
    if (
        point.dist is None
        or TrustedPlugin(point.dist.name, point.dist.version, point.value) != trusted
    ):
        raise PermissionError("unavailable")
    session.provider(selected, name, approved=approved)
    provider = point.load()
    session.provider(selected, name, approved=approved)
    if not callable(provider):
        raise PermissionError("unavailable")
    result = provider(selected)
    session.provider(selected, name, approved=approved)
    return result
