"""Render a local preview from the host’s current review grants."""

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from html import escape
from pathlib import Path

from .projects import Selection
from .workspace import Workspace
from .workspace_context import ReviewGrants, workspace_context


def _page(
    heading: str,
    message: str,
    questions: str = "",
    *,
    title: str = "Review questions",
    context: str = "Review preview",
    styles: tuple[str, ...] = (
        "node_modules/@kb.ui/css/dist/styles.css",
        "examples/kinelab.css",
    ),
) -> str:
    links = "".join(f'<link rel="stylesheet" href="{escape(url)}">' for url in styles)
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Kinelab</title>
{links}
<main class="review-page">
  <p class="kb-status">
    <svg aria-hidden="true" width="50" height="32" viewBox="0 0 50 32" fill="none">
      <path d="M3 26C17 26 15 6 27 6S37 26 47 26" stroke="currentColor" stroke-width="3"/>
      <g fill="currentColor">
        <circle cx="4" cy="26" r="3"/>
        <circle cx="16" cy="16" r="3.5"/>
        <circle cx="27" cy="6" r="5"/>
        <circle cx="46" cy="26" r="3"/>
      </g>
    </svg>
    <b>Kinelab</b> · {escape(context)}
  </p>
  <h1>{escape(heading)}</h1>
  <p>{escape(message)}</p>
  {questions}
</main></html>"""


def loading_page() -> str:
    return _page("Loading review questions", "Wait while Kinelab checks your access.")


def review_page(
    registry: Path,
    selection: Selection,
    workspace: Workspace,
    *,
    grants: ReviewGrants,
    providers: AbstractSet[str],
    guidance: Mapping[tuple[Selection, str], str] | None = None,
) -> str:
    try:
        context = workspace_context(
            registry, selection, workspace, grants=grants, providers=providers
        )
    except PermissionError:
        return _page("Access denied", "Ask the project owner to check your access.")
    except ValueError:
        return _page("Couldn’t load the project", "Check the project configuration and retry.")

    if not context["reviews"]:
        return _page(
            "No questions available",
            "Ask the project owner which coverage questions are available to you.",
        )

    questions = []
    for review in context["reviews"]:
        key = (selection, review["id"])
        advice = guidance.get(key) if guidance is not None else None
        if not advice:
            advice = (
                "Run kinelab preflight with the plan, baseline and candidate files. "
                "Check for missing or extra intervals and changes to the scoring tool."
            )
        questions.append(f"""<details name="question">
          <summary>{escape(review["label"])}</summary>
          <p>{escape(advice)}</p>
        </details>""")
    return _page(
        f"Review questions for {context['project']}",
        "Choose a question to see how to check coverage. No results are loaded. "
        "This preview can’t verify file contents or judge motion quality.",
        f'<div class="questions">{"".join(questions)}</div>',
    )
