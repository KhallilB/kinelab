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
<style>
body {{font-family:var(--kb-font-sans,system-ui);line-height:1.5}}
main {{max-width:60rem;margin:6vh auto;padding:1rem}}
h1 {{font-size:clamp(1.65rem,5vw,2.5rem);line-height:1.15;margin:.5rem 0}}
h2 {{font-size:1.2rem;margin-bottom:1rem}}
article {{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,21rem),1fr));
gap:2rem;margin:2rem 0}}
table {{margin-top:1rem}}
th,td {{overflow-wrap:anywhere}}
summary {{cursor:pointer;padding-block:.5rem}}
</style>
<main>
  <p class="kb-status">Kinelab · Synthetic example</p>
  <h1>Did both runs cover the plan?</h1>
  <p>Compare each run with the same plan. A missing interval can hide a failure.</p>
  <article>
    {panel("Incomplete run", partial)}
    {panel("After restoring the interval", complete)}
  </article>
  <details><summary>What does a match tell me?</summary>
    <p>Both lists cover the planned intervals and declare the same split, dataset and
    evaluator. This check cannot verify file contents or tell you which animation is better.</p>
  </details>
</main></html>""")
