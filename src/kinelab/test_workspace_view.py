import json
import re
import runpy
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.workspace_view import workspace_view

EXAMPLES = Path(__file__).parents[2] / "examples"


def projections(page):
    data = re.search(r'<script id="previews" type="application/json">(.*?)</script>', page)
    return json.loads(data.group(1))


def test_sample_keeps_order_and_does_not_grant_operations():
    page = runpy.run_path(str(EXAMPLES / "workspace.py"))["render"]()
    movement, layers, blank = projections(page)
    assert [p["project"] for p in (movement, layers, blank)] == ["movement", "layers", "blank"]
    assert movement["sections"][-2:] == ["reviews", "research"]
    assert len(movement["reviews"]) == 2
    assert layers["sections"] == ["overview", "library", "studio", "reviews"]
    assert blank["sections"] == ["overview"] and blank["reviews"] == []
    for preview in (movement, layers, blank):
        assert preview["operations"] == [] and preview["mode"] == "preview"
        assert preview["access_revision"]
        sample = EXAMPLES / "workspaces" / (preview["project"] + ".toml")
        assert preview["evidence_revision"] == sha256(sample.read_bytes()).hexdigest()


def test_new_questions_are_text_in_both_views():
    source = b"""schema = "workspace-v1"
project = "turn"
capabilities = ["timeline"]
[[reviews]]
id = "wrap"
label = "</script><b>Loop?</b>"
capability = "timeline"
"""
    approved = (source, sha256(source).hexdigest(), "grant-v2")
    page = workspace_view([approved])
    assert "</script><b>" not in page
    assert "&lt;b&gt;Loop?&lt;/b&gt;" in page
    assert projections(page)[0]["reviews"][0]["label"] == "</script><b>Loop?</b>"
    with pytest.raises(ValueError):
        workspace_view([approved, approved])


def test_an_unapproved_change_is_rejected_before_rendering():
    source = (EXAMPLES / "workspaces" / "blank.toml").read_bytes()
    with pytest.raises(ValueError):
        workspace_view([(source + b" ", sha256(source).hexdigest(), "grant-v1")])


def test_no_approved_projects_explains_recovery_without_scripts():
    page = workspace_view([])
    fallback = page.split('<div id="text-view">')[1].split("</div>")[0]
    assert "refreshed preview" in fallback
