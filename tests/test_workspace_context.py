import json
import tomllib
from pathlib import Path
from subprocess import run

import pytest

from kinelab.projects import resolve_project
from kinelab.workspace import Workspace
from kinelab.workspace_context import ReviewGrants, workspace_context


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "projects.toml"
    with path.open("w") as stream:
        stream.write('schema = "projects-v1"\n')
        for name in ("court", "robot", "blank"):
            (tmp_path / name).mkdir()
            stream.write(f"""[projects.{name}]
root = "{name}"
policy_version = "v1"
capabilities = ["coverage"]
""")
    return path


def select(registry, project):
    return resolve_project(registry, {"project": project, "capability": "coverage"})


def questions(project, label):
    return Workspace.model_validate(
        {
            "schema": "workspace-v1",
            "project": project,
            "capabilities": ["coverage", "timeline"],
            "reviews": [
                {"id": "gap", "label": label, "capability": "coverage"},
                {"id": "extra", "label": "Restricted", "capability": "coverage"},
                {"id": "clip", "label": "Unsupported", "capability": "timeline"},
            ],
        }
    )


def test_same_id_shows_only_the_selected_approved_question(registry):
    for project, label in (("court", "Possession"), ("robot", "Handoff")):
        selected = select(registry, project)
        grants = ReviewGrants(selected, frozenset({"gap", "clip"}))
        approved = registry.parent / project / "approved.toml"
        approved.write_text(f"""schema = "workspace-v1"
project = "{project}"
capabilities = ["coverage"]
[[reviews]]
id = "gap"
label = "{label}"
capability = "coverage"
""")
        cli = run(
            ["kinelab", "workspace", str(approved), "--json"],
            capture_output=True,
            check=True,
        )
        context = workspace_context(
            registry,
            selected,
            questions(project, label),
            grants=grants,
            providers={"coverage", "timeline"},
        )
        assert context == json.loads(cli.stdout)
        assert context["sections"] == ["overview", "reviews"]
        assert context["operations"] == []


@pytest.mark.parametrize(
    ("review_ids", "providers"),
    [({"gap"}, set()), (set(), {"coverage"})],
)
def test_missing_provider_or_grant_hides_questions(registry, review_ids, providers):
    selected = select(registry, "court")
    context = workspace_context(
        registry,
        selected,
        questions("court", "Restricted"),
        grants=ReviewGrants(selected, frozenset(review_ids)),
        providers=providers,
    )
    assert context["reviews"] == context["operations"] == []
    assert context["sections"] == ["overview"]
    assert "Restricted" not in json.dumps(context)


def test_project_switch_and_policy_changes_require_fresh_access(registry):
    selected = select(registry, "court")
    grants = ReviewGrants(selected, frozenset({"gap"}))

    def discover(workspace):
        return workspace_context(
            registry, selected, workspace, grants=grants, providers={"coverage"}
        )

    with pytest.raises(PermissionError, match="^unavailable$"):
        discover(questions("robot", "Handoff"))
    original = registry.read_text()
    registry.write_text(original.replace('"v1"', '"v2"', 1))
    with pytest.raises(PermissionError, match="^unavailable$"):
        discover(questions("court", "Possession"))
    registry.write_text(original.replace('["coverage"]', "[]", 1))
    with pytest.raises(PermissionError, match="^unavailable$"):
        discover(questions("court", "Possession"))

    blank = Path(__file__).parents[1] / "examples" / "workspaces" / "blank.toml"
    workspace = Workspace.model_validate(tomllib.loads(blank.read_text()))
    blank_selection = select(registry, "blank")
    context = workspace_context(
        registry,
        blank_selection,
        workspace,
        grants=ReviewGrants(blank_selection, frozenset()),
        providers=set(),
    )
    assert context == workspace.preview()
    assert context["sections"] == ["overview"]


@pytest.mark.parametrize("project", ["court", "robot"])
def test_fresh_selection_cannot_reuse_old_grants_for_updated_question(registry, project):
    grants = ReviewGrants(select(registry, "court"), frozenset({"gap"}))
    registry.write_text(registry.read_text().replace('"v1"', '"v2"', 1))
    with pytest.raises(PermissionError, match="^unavailable$"):
        workspace_context(
            registry,
            select(registry, project),
            questions(project, "Updated label"),
            grants=grants,
            providers={"coverage"},
        )
