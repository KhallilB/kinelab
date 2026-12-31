import re
import runpy
from dataclasses import replace
from pathlib import Path
from shutil import copy

import pytest

from kinelab.projects import resolve_project
from kinelab.review_page import loading_page, review_page
from kinelab.workspace import Workspace
from kinelab.workspace_context import ReviewGrants


@pytest.fixture
def project(tmp_path):
    registry = tmp_path / "projects.toml"
    registry.write_text("""schema = "projects-v1"
[projects.motion]
root = "."
policy_version = "v1"
capabilities = ["coverage"]
""")
    selected = resolve_project(registry, {"project": "motion", "capability": "coverage"})
    workspace = Workspace.model_validate(
        {
            "schema": "workspace-v1",
            "project": "motion",
            "capabilities": ["coverage"],
            "reviews": [
                {"id": key, "label": label, "capability": "coverage"}
                for key, label in [
                    ("turn", "Turn"),
                    ("step", "Step"),
                    ("stop", "Stop"),
                    ("jump", "<script>jump</script>"),
                    ("restricted", "Unlisted take"),
                ]
            ],
        }
    )
    grants = ReviewGrants(selected, frozenset({"turn", "step", "stop", "jump"}))
    return registry, selected, workspace, grants


def test_questions_are_closed_and_only_approved_labels_reach_html(project):
    registry, selected, workspace, grants = project
    page = review_page(registry, selected, workspace, grants=grants, providers={"coverage"})

    assert page.count("<summary>") == 4
    assert not re.search(r"<details\b[^>]*\sopen\b", page)
    assert "Unlisted take" not in page
    assert "restricted" not in page
    assert "<script" not in page
    assert "&lt;script&gt;jump&lt;/script&gt;" in page
    assert page.index("No results") < page.index("<summary>")


@pytest.mark.parametrize(
    ("state", "heading"),
    [
        ("loading", "Loading review questions"),
        ("empty", "No questions available"),
        ("denied", "Access denied"),
        ("failed", "Couldn’t load the project"),
    ],
)
def test_unavailable_states_have_no_question_or_control(project, state, heading):
    registry, selected, workspace, grants = project
    if state == "loading":
        page = loading_page()
    else:
        if state == "denied":
            registry.write_text(registry.read_text().replace('"v1"', '"v2"'))
        elif state == "failed":
            registry.unlink()
        providers = set() if state == "empty" else {"coverage"}
        page = review_page(registry, selected, workspace, grants=grants, providers=providers)

    assert f"<h1>{heading}</h1>" in page
    assert "Unlisted take" not in page
    assert "Turn" not in page
    assert "<summary" not in page
    assert "<button" not in page
    assert str(registry) not in page


def test_advice_is_project_scoped_and_plain_text_with_a_fallback(project):
    registry, selected, workspace, grants = project
    other = replace(selected, project="other")
    page = review_page(
        registry,
        selected,
        workspace,
        grants=grants,
        providers={"coverage"},
        guidance={
            (selected, "turn"): "Check <turn> & stop",
            (other, "turn"): "Other project advice",
            (other, "step"): "Other project advice",
            (selected, "restricted"): "Unlisted advice",
        },
    )

    assert "<summary>Turn</summary>" in page
    assert "Check &lt;turn&gt; &amp; stop" in page
    assert "Other project advice" not in page
    assert "Unlisted advice" not in page
    assert page.count("kinelab preflight") == 3


@pytest.mark.parametrize("change", ["root", "policy_version"])
def test_new_selection_does_not_inherit_guidance(project, change):
    registry, selected, workspace, grants = project
    guidance = {(selected, "turn"): "Old guidance"}
    original = review_page(
        registry, selected, workspace, grants=grants, providers={"coverage"}, guidance=guidance
    )
    assert "Old guidance" in original
    if change == "root":
        (registry.parent / "new").mkdir()
        registry.write_text(registry.read_text().replace('"."', '"new"'))
    else:
        registry.write_text(registry.read_text().replace('"v1"', '"v2"'))
    current = resolve_project(registry, {"project": "motion", "capability": "coverage"})
    page = review_page(
        registry,
        current,
        workspace,
        grants=ReviewGrants(current, grants.review_ids),
        providers={"coverage"},
        guidance=guidance,
    )
    assert "Old guidance" not in page
    assert "kinelab preflight" in page


@pytest.mark.parametrize(
    ("before", "after", "heading"),
    [
        ("movement", "removed", "Access denied"),
        ("demo-v1", "demo-v2", "Access denied"),
        ("locomotion-demo", ".", "Access denied"),
        ("schema", "invalid", "Couldn’t load the project"),
    ],
)
def test_sample_refuses_changed_registry(tmp_path, before, after, heading):
    examples = Path(__file__).parents[2] / "examples"
    script = copy(examples / "review.py", tmp_path)
    (tmp_path / "locomotion-demo").mkdir()
    source = (examples / "review.toml").read_text()
    (tmp_path / "review.toml").write_text(source.replace(before, after))
    page = runpy.run_path(script)["render"]()
    assert f"<h1>{heading}</h1>" in page
    assert "<summary" not in page
    assert "plan.toml" not in page
    assert str(tmp_path) not in page
