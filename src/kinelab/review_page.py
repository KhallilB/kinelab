"""Shared HTML shell for local previews."""

from html import escape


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
