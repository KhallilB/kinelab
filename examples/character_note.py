"""Compare synthetic hand motion offline or import one reviewed note."""

import argparse
import json
from html import escape
from pathlib import Path

from character_choices import book, evidence

from kinelab.character_decisions import CharacterDecision
from kinelab.review_page import _page


def import_note(root, path):
    try:
        item = CharacterDecision.model_validate_json(path.read_bytes())
        variant = item.scope.removeprefix("courier-")
        decisions = book(root, variant)
    except (ValueError, OSError):
        raise ValueError("invalid_draft") from None
    saved = decisions.save(item)
    return {"code": "saved", "reference": saved.reference}


def pin_id(variant, citation):
    return f"{variant}-{citation.recording_id}-{citation.side}"


def pin_label(variant, citation):
    a, b = citation.ticks
    return f"{variant.title()} · {citation.recording_id} recording · {citation.side} · ticks {a}–{b}"


def trace(name, data, distance, samples):
    xs = data["positions_cm"][name]
    points = [f"{12 + 76 * i},{48 - 12 * x}" for i, x in enumerate(xs)]
    start, end = samples
    path = " ".join(points)
    selected = " ".join(points[start : end + 1])
    positions = " → ".join(map(str, xs))
    return f"""
    <div class="trace">
      <h3>{name.title()}</h3>
      <svg aria-hidden="true" viewBox="0 0 176 84" fill="none" stroke="currentColor">
        <path d="M 0 48 H 176" stroke-dasharray="3 4" opacity=".45"/>
        <polyline points="{path}" stroke-width="2"/>
        <polyline points="{selected}" stroke-width="5" stroke-linecap="round"/>
      </svg>
      <strong>{positions} cm</strong><br>
      Direction changes · {data["reversals"][name]}<br>
      Pinned travel · {distance:g} cm
    </div>"""


def panel(variant, row, base):
    c = row.citation
    data = evidence(c.recording_id)
    template = escape(json.dumps(base | {"transition": row.model_dump(mode="json")}))
    ticks = ", ".join(map(str, data["ticks"]))
    return f"""
    <div id="{pin_id(variant, c)}" class="pin">
      <h2 tabindex="-1">{pin_label(variant, c)}</h2>
      <p>Local frames {c.samples[0]}–{c.samples[1]} · One tick is 1/30 s.</p>
      <div class="pair">
        {trace("original", data, row.original, c.samples)}
        {trace(variant, data, row.draft, c.samples)}
      </div>
      <p>Hand position along X at ticks {ticks}. The thick segment marks the pin.
      Travel measures distance, regardless of direction.</p>
      <details class="editor" hidden>
        <summary>Add a note</summary>
        <form autocomplete="off" data-base="{template}">
          <fieldset><legend>What should happen to {variant.title()}?</legend>
            <label><input type="radio" name="choice" value="Keep" required> Keep</label>
            <label><input type="radio" name="choice" value="Discard"> Discard</label>
            <label><input type="radio" name="choice" value="Revise"> Revise</label>
          </fieldset>
          <label>Reason (one line, up to 240 characters)
            <input type="text" name="note" required maxlength="240" pattern=".*\\S.*">
          </label>
          <button class="kb-button">Download draft</button>
          <button type="button">Cancel note</button>
        </form>
        <p role="status"></p>
      </details>
    </div>"""


def history_entry(variant, item):
    c = item.transition.citation
    return f"""
    <details>
      <summary>{item.choice} · {pin_label(variant, c)}</summary>
      <p class="reason">{escape(item.note)}</p>
      <p>Original · <code>{item.original}</code></p>
      <p>{variant.title()} · <code>{c.draft}</code></p>
      <p>Saved reference · <code>{item.reference}</code></p>
      <button hidden data-pin="{pin_id(variant, c)}">Show saved pin</button>
    </details>"""


def render(root):
    panels, history = [], []
    for variant in ("turn", "steady"):
        decisions = book(root, variant)
        records = decisions.history()
        source = decisions.source()
        base = {
            "version": "character-decision-v1",
            "scope": decisions.scope,
            "character": source.character,
            "reviewer": decisions.reviewer,
            "original": source.original,
            "parent": source.parent,
            "revision": decisions.revision(),
            "previous": records[-1].reference if records else None,
        }
        panels.extend(panel(variant, row, base) for row in source.transitions)
        history.extend(history_entry(variant, item) for item in reversed(records))
    script = Path(__file__).with_suffix(".js").read_text()
    content = f"""
<nav hidden aria-label="Pin a hand transition">
  <label>Variation<br><select id="variant">
    <option value="turn">Turn</option><option value="steady">Steady</option>
  </select></label>
  <label>Recording<br><select id="recording">
    <option value="first">First</option><option value="last">Last</option>
  </select></label>
  <label>Transition<br><select id="side">
    <option value="entry">Entry</option><option value="exit">Exit</option>
  </select></label>
  <button id="follow">Inspect the last reversal</button>
  <button hidden id="back"></button>
</nav>
<noscript>All pins are listed below. Enable scripts to download a note.</noscript>
<div role="status" id="selection"></div>
{"".join(panels)}
<h2>Saved reasons</h2>
{"".join(history) or "<p>No notes saved yet.</p>"}
<p>Record the choice yourself. Chat can read shared reasons.
Choices leave both versions intact. Unfinished notes stay on this page until reload.</p>
<details id="instructions">
  <summary>How to save a downloaded draft</summary>
  <p>Review the downloaded file. Use the same choices folder and replace FILE
  with the draft path. Run this yourself from the checkout.</p>
  <code>.venv/bin/python examples/character_note.py "$choices" --import-note FILE</code>
  <p>Check for “saved” and the reference. If the result is unclear or stale,
  check the history before retrying. Regenerate and reopen this page to see saved reasons.</p>
  <code>.venv/bin/python examples/character_note.py "$choices" &gt; note.html</code>
</details>
<script>{script}</script>"""
    return _page(
        "Should the hand change direction?",
        "Every version turns back in the first recording. Only Turn does in the last."
        " Compare the same local frames before deciding.",
        content,
        title="Courier hand review",
        context="Synthetic review · Courier",
        styles=(
            "node_modules/@kb.ui/css/dist/styles.css",
            "examples/kinelab.css",
            "examples/character_note.css",
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("--import-note", type=Path)
    args = parser.parse_args()
    try:
        if args.import_note:
            print(json.dumps(import_note(args.root, args.import_note)))
        else:
            print(render(args.root))
    except ValueError as error:
        print(json.dumps({"code": str(error)}))
        raise SystemExit(1) from None
