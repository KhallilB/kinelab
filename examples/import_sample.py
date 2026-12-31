"""Review one approved distance sample on loopback."""

from argparse import ArgumentParser
from hashlib import sha256
from html import escape
from pathlib import Path

from kinelab.cli import _configuration, _csv_policy
from kinelab.ingest import ImportRequest
from kinelab.onboarding import guide_import
from kinelab.review_form import make_server
from kinelab.review_page import _page

PROFILE = "43062fb044cbc66b282a3c5a2c22dbb1c98305f4fe331859d5b72585b2f16c68"
COLUMNS = {"distance": "distance", "frame": "frame", "clip": "clip"}
UNITS = {"": "Choose a unit", "cm": "Centimetres (cm)", "m": "Metres (m)"}


def import_action(source: Path, store: Path):
    def read(name):
        if name == "measurements":
            return _configuration(source / "distance.csv")
        profile = _configuration(source / "distance.toml")
        if name != "profile" or sha256(profile).hexdigest() != PROFILE:
            raise ValueError
        return profile

    def evaluate(fields, apply, *, reconcile=False):
        errors = {}
        if fields["column"] != "distance":
            errors["column"] = "Choose distance for the stride measurement."
        if fields["unit"] != "cm":
            errors["unit"] = "Choose centimetres to match the recorded unit."
        if errors:
            return {"status": "invalid", "code": "mapping_mismatch", "errors": errors}
        result = guide_import(
            reconcile=reconcile,
            store=store,
            request=ImportRequest(
                project="study", source_id="measurements", mapping_id="profile"
            ),
            approved_project="study",
            split="demo",
            current_policy=lambda: _csv_policy(source / "import.json", project="study"),
            read=read,
            apply=apply,
        )

        if result["code"] == "publication_unconfirmed":
            result["preview_sha256"] = apply
        return result

    return evaluate


def render(*, token, fields, result, saved):
    result = result or {}
    status = result.get("status")
    errors = result.get("errors", {})
    title = "Map a distance"
    subtitle = "Choose the column and unit for the stride measurement."
    feedback = ""
    confirm = ""
    retry = result.get("code") == "publication_unconfirmed"
    if errors:
        links = "".join(f'<li><a href="#{key}">{text}</a></li>' for key, text in errors.items())
        feedback = f"<h2>Check the mapping</h2>Nothing was saved.<ul>{links}</ul>"
    elif status == "invalid":
        message = result["message"]
        if result["code"] in ("stale_preview", "stale_import"):
            message = "The preview changed. Choose Preview import to check the current mapping."
        feedback = f"<h2>Check the import</h2>{escape(message)}"
    elif status == "preview":
        title = "Review the import"
        subtitle = "Check the distance column and conversion before saving."
        clock = result["timebase"]
        feedback = f"""<h2>Ready to save</h2>
          {result["rows"]} row · centimetres to metres ·
          {clock["numerator"]}/{clock["denominator"]} second per tick.
          This preview saved nothing."""
    if retry or status == "preview":
        action = "Check saved import" if retry else "Save import"
        confirm = f"""<form method="post" action="/">
          <input type="hidden" name="token" value="{escape(token)}">
          <input type="hidden" name="preview_sha256" value="{result["preview_sha256"]}">
          <input type="hidden" name="column" value="distance">
          <input type="hidden" name="unit" value="cm">
          <button class="kb-button" name="action" value="{"check" if retry else "save"}">{action}</button>
          <button class="kb-button" name="action" value="edit">Change mapping</button>
        </form>"""
    elif status == "saved":
        title = "Import saved"
        subtitle = "The original CSV and its approved mapping are unchanged."
        feedback = "<h2>Keep the import ID</h2>The receipt is in your local store."

    def select(key, label, choices):
        options = "".join(
            f'<option value="{value}"{" selected" if fields.get(key) == value else ""}>{text}</option>'
            for value, text in choices.items()
        )
        attrs = f' aria-invalid="true" aria-describedby="{key}-error"' if key in errors else ""
        error = f'<span id="{key}-error">{errors[key]}</span>' if key in errors else ""
        return f"""<div><label for="{key}">{label}</label>
        <select id="{key}" name="{key}"{attrs}>{options}</select>{error}</div>"""

    if feedback:
        tone = "attention" if status == "invalid" else "info"
        feedback = f"""<div tabindex="-1" autofocus class="kb-callout" data-tone="{tone}">
                         {feedback}</div>"""
    history = ""
    if saved:
        history = f"""<aside><h2>Last saved in this session</h2>
        Distance · cm to m <code>{saved["preview_sha256"]}</code></aside>"""
    draft = f"""<form method="post" action="/">
        <input type="hidden" name="token" value="{escape(token)}">
        <div class="mapping">{select("column", "Value column", COLUMNS)}
          {select("unit", "Recorded unit", UNITS)}</div>
        <button class="kb-button" name="action" value="preview">Preview import</button>
    </form>"""
    if confirm:
        draft = ""
    elif status == "saved":
        draft = f"<details><summary>Change mapping</summary>{draft}</details>"
    return _page(
        title,
        subtitle,
        f"""<div id="import">{feedback}{confirm}
        <div class="source"><h2>distance.csv</h2><dl>
        <dt>Measurement</dt><dd>Stride</dd>
        <dt>Recorded unit</dt><dd>Centimetres (cm)</dd>
        <dt>Clock</dt><dd>60 ticks per second</dd></dl></div>
        {draft}{history}</div>""",
        title=title,
        context="Study · Import",
        styles=("/style.css",),
    )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    kbui = folder.parent / "node_modules/@kb.ui/css/dist/styles.css"
    styles = (kbui.read_bytes() if kbui.exists() else b"") + (
        folder / "kinelab.css"
    ).read_bytes()
    with make_server(
        evaluate=import_action(folder / "csv-preview", args.store), render=render, css=styles
    ) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
