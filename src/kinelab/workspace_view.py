"""Build a local page only from host-approved, display-safe samples."""

import json
import tomllib
from collections.abc import Iterable
from hashlib import sha256
from html import escape

from .review_page import _page
from .workspace import Workspace


def workspace_view(sources: Iterable[tuple[bytes, str, str]]) -> str:
    previews = {}
    text = []
    for source, digest, access in sources:
        if not access or sha256(source).hexdigest() != digest:
            raise ValueError("unapproved sample")
        workspace = Workspace.model_validate(tomllib.loads(source.decode()))
        if workspace.project in previews:
            raise ValueError("duplicate project")
        preview = workspace.preview()
        previews[workspace.project] = dict(
            preview, access_revision=access, evidence_revision=digest, size=len(source)
        )
        questions = "".join(f"<li>{escape(q.label)}</li>" for q in workspace.reviews)
        text.append(
            f"<h2>{escape(workspace.project)}</h2><p>{', '.join(preview['sections'])}</p>"
            + (f"<ul>{questions}</ul>" if questions else "<p>No reviews. Add a question.</p>")
        )
    empty = "No projects available. Ask the project owner for a refreshed preview."
    if not text:
        text.append(f"<p>{empty}</p>")
    data = json.dumps(list(previews.values())).replace("<", r"\u003c")
    return _page(
        "Explore a workspace",
        "This page lists approved projects and their review questions. "
        "This preview can’t run checks or verify motion.",
        f"""<div id="workspace" hidden>
          <div class="workspace-controls">
            <label for="project">Project</label>
            <select id="project"></select>
            <button id="choose">Choose sample file</button>
            <input type="file" hidden id="file" accept=".toml">
            <button hidden id="resume">Review switch</button>
          </div>
          <p id="status" role="status" tabindex="-1" data-empty="{empty}"></p>
          <dialog id="confirm" aria-labelledby="prompt">
            <h2 id="prompt"></h2>
            <p>Switching clears the selected question and its brief.</p>
            <button id="cancel" autofocus>Cancel</button>
            <button id="open">Open project</button>
          </dialog>
          <nav id="destinations" aria-label="Project screens"></nav>
          <div id="view"></div>
        </div>
        <div id="text-view">{"".join(text)}</div>
        <script id="previews" type="application/json">{data}</script>
        <script src="examples/workspace.js" defer></script>""",
    )
