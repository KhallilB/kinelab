"""Render both synthetic comparisons as a standalone HTML page."""

import tomllib
from html import escape
from pathlib import Path

from kinelab.feedback import next_step
from kinelab.pairing import Comparison, Coverage, compare


def example(name: str) -> Coverage:
    path = Path(__file__).with_name("locomotion-demo") / f"{name}.toml"
    with path.open("rb") as stream:
        return Coverage.model_validate(tomllib.load(stream))


def panel(title: str, result: Comparison) -> str:
    tone = "success" if result.status == "matched" else "attention"
    rows = "".join(
        f'<tr class="kb-table-row"><th scope="row" class="kb-table-rowheader">{name}</th>'
        f'<td class="kb-table-cell">{diff.missing}</td>'
        f'<td class="kb-table-cell">{diff.unexpected}</td></tr>'
        for name, diff in (("Baseline", result.baseline), ("Candidate", result.candidate))
    )
    return f"""
    <section>
      <h2>{escape(title)}</h2>
      <div class="kb-callout" data-tone="{tone}">
        <div class="kb-callout-content">
          <strong class="kb-callout-title">Coverage {result.status}</strong>
          <p class="kb-callout-body">{escape(next_step(result))}</p>
        </div>
      </div>
      <table class="kb-table" data-density="dense">
        <caption class="kb-table-caption">{result.expected} planned intervals</caption>
        <thead class="kb-table-head"><tr class="kb-table-row">
          <th scope="col" class="kb-table-columnheader">Run</th>
          <th scope="col" class="kb-table-columnheader">Missing</th>
          <th scope="col" class="kb-table-columnheader">Extra</th>
        </tr></thead>
        <tbody class="kb-table-body">{rows}</tbody>
      </table>
    </section>"""


if __name__ == "__main__":
    plan, baseline = example("plan"), example("baseline")
    partial = compare(plan, baseline, example("partial"))
    complete = compare(plan, baseline, example("candidate"))
    print(f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Compare animation runs · Kinelab</title>
<link rel="stylesheet" href="node_modules/@kb.ui/css/dist/styles.css">
<link rel="stylesheet" href="examples/kinelab.css">
<main>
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
    <b>Kinelab</b> · Synthetic example
  </p>
  <h1>Test coverage before and after restoring the stop</h1>
  <p>The plan lists a walk, a turn and a stop. The first candidate leaves out the stop.</p>
  <article>
    {panel("Incomplete run", partial)}
    {panel("After restoring the interval", complete)}
  </article>
  <details><summary>What a match means</summary>
    <p>Both runs list the planned intervals, test group, dataset hash and scoring tool hash.
    Verify the source files and review the animation separately.</p>
  </details>
</main></html>""")
