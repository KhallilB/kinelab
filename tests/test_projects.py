import pytest

from kinelab.projects import resolve_project
from kinelab.workspace import Workspace


@pytest.fixture
def registry(tmp_path):
    for name in ("possession", "handoff"):
        root = tmp_path / name
        root.mkdir()
        (root / "window-1").write_text(name)
    path = tmp_path / "projects.toml"
    path.write_text(
        """schema = "projects-v1"
[projects.court]
root = "possession"
policy_version = "v1"
capabilities = ["coverage"]

[projects.robot]
root = "handoff"
policy_version = "v2"
capabilities = ["coverage"]
"""
    )
    return path


def test_same_window_uses_selected_project_root_and_policy(registry):
    court = resolve_project(registry, {"project": "court", "capability": "coverage"})
    robot = resolve_project(registry, {"project": "robot", "capability": "coverage"})
    assert (court.root / "window-1").read_text() == "possession"
    assert (robot.root / "window-1").read_text() == "handoff"
    assert (court.policy_version, robot.policy_version) == ("v1", "v2")
    with pytest.raises(PermissionError):
        resolve_project(registry, {"project": "missing", "capability": "coverage"})


@pytest.mark.parametrize("key", ["executable", "root", "env", "policy_version", "project"])
def test_request_cannot_redirect_an_approved_operation(registry, key):
    request = {"project": "court", "capability": "coverage", key: "../secret"}
    with pytest.raises(ValueError, match="^invalid_request$"):
        resolve_project(registry, request)


def test_preview_does_not_authorize_an_operation(registry):
    preview = Workspace.model_validate(
        {
            "schema": "workspace-v1",
            "project": "court",
            "capabilities": ["timeline"],
            "reviews": [],
        }
    ).preview()
    with pytest.raises(ValueError, match="^invalid_request$"):
        resolve_project(registry, preview)
    with pytest.raises(PermissionError):
        resolve_project(registry, {"project": preview["project"], "capability": "timeline"})


def test_revoked_access_is_not_reused_when_registry_changes(registry):
    request = {"project": "court", "capability": "coverage"}
    resolve_project(registry, request)
    registry.write_text(registry.read_text().replace('["coverage"]', "[]"))
    with pytest.raises(PermissionError):
        resolve_project(registry, request)
    registry.write_text('executable = "secret"\n' + registry.read_text())
    with pytest.raises(ValueError, match="^invalid_registry$"):
        resolve_project(registry, request)


def test_missing_root_blocks_access_without_exposing_its_path(registry):
    registry.write_text(registry.read_text().replace("possession", "secret"))
    with pytest.raises(ValueError, match="^invalid_root$"):
        resolve_project(registry, {"project": "court", "capability": "coverage"})
