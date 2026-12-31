import json
from pathlib import Path
from subprocess import run

import pytest

EXAMPLES = Path(__file__).parents[2] / "examples" / "workspaces"


def preview(path, *options):
    return run(
        ["kinelab", "workspace", str(path), *options],
        check=False,
        capture_output=True,
        text=True,
    )


def test_project_switch_keeps_shared_order_and_only_current_reviews():
    movement = preview(EXAMPLES / "movement.toml", "--json")
    layers = preview(EXAMPLES / "layers.toml", "--json")
    assert movement.returncode == layers.returncode == 0
    first, second = json.loads(movement.stdout), json.loads(layers.stdout)
    assert first["project"] != second["project"]
    assert "research" in first["sections"]
    assert second["sections"] == ["overview", "library", "studio", "reviews"]
    assert [r["id"] for r in second["reviews"]] == ["wrap"]
    assert second["mode"] == "preview" and second["operations"] == []
    human = preview(EXAMPLES / "layers.toml")
    assert "Loop seam" in human.stdout and "Heel contact" not in human.stdout


def test_explicit_empty_project_has_no_inherited_work():
    result = preview(EXAMPLES / "blank.toml", "--json")
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["sections"] == ["overview"]
    assert data["reviews"] == data["capabilities"] == []


@pytest.mark.parametrize(
    "change",
    [
        'capabilities = ["unknown"]',
        'capabilities = ["timeline", "timeline"]',
        "capabilities = []",
        'capabilities = ["timeline"]\ncommand = "private-value"',
        'capabilities = ["timeline"]\nreviews = []',
        'capabilities = ["timeline"]\n[[reviews]]\nid = "edge"\nlabel = "B"\ncapability = "timeline"',
        "",
    ],
)
def test_invalid_declarations_refuse_without_echoing_input(tmp_path, change):
    path = tmp_path / "private-value.toml"
    path.write_text(
        'schema = "workspace-v1"\nproject = "sample"\n'
        + change
        + '\n[[reviews]]\nid = "edge"\nlabel = "A"\ncapability = "timeline"'
    )
    result = preview(path, "--json")
    assert result.returncode == 2
    assert json.loads(result.stdout) == {"status": "invalid", "input": "workspace"}
    assert "private-value" not in result.stdout + result.stderr


def test_preview_explains_whether_to_fix_the_path_or_the_file(tmp_path):
    missing = preview(tmp_path / "private.toml")
    invalid = preview(EXAMPLES / "unavailable.toml")
    assert missing.returncode == invalid.returncode == 2
    assert "path" in missing.stdout and "private.toml" not in missing.stdout
    assert "workspace-v1" in invalid.stdout and "review" in invalid.stdout
    assert "Loop seam" not in invalid.stdout
