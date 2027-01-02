import json
import subprocess
import sys
from runpy import run_path


def run(root, *args, status=0):
    result = subprocess.run(
        [sys.executable, "examples/character_note.py", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == status, result.stderr
    return result.stdout


def test_draft_needs_explicit_import_and_reopens_at_the_original_pin(tmp_path):
    book = run_path("examples/character_choices.py")["book"](tmp_path, "turn")
    target = book.source().transitions[-1]
    pending = book.prepare(target, choice="Revise", note="Check <hand> at the exit")
    draft = tmp_path / "note.json"
    draft.write_text(pending.model_dump_json())
    assert "Check &lt;hand&gt;" not in run(tmp_path)
    assert not book.history()
    for _ in range(2):
        result = json.loads(run(tmp_path, "--import-note", draft))
        assert result == {"code": "saved", "reference": pending.reference}
    assert book.history() == (pending,)
    page = run(tmp_path)
    assert pending.reference in page
    assert f"Original · <code>{pending.original}</code>" in page
    assert f"Turn · <code>{target.citation.draft}</code>" in page
    assert "Check &lt;hand&gt; at the exit" in page
    assert "Check <hand>" not in page
    assert "21–22" in page and "11–12" in page
    draft.write_text(pending.model_copy(update={"note": "Changed"}).model_dump_json())
    assert (
        json.loads(run(tmp_path, "--import-note", draft, status=1))["code"] == "stale_decision"
    )
    assert book.history() == (pending,)


def test_import_cannot_move_another_variations_evidence_or_echo_bad_input(tmp_path):
    book = run_path("examples/character_choices.py")["book"]
    steady = book(tmp_path, "steady")
    pending = steady.prepare(steady.source().transitions[0], choice="Keep", note="Smooth")
    draft = tmp_path / "note.json"
    for payload in (
        pending.model_copy(update={"scope": "courier-turn"}).model_dump_json(),
        "private-input",
    ):
        draft.write_text(payload)
        result = run(tmp_path, "--import-note", draft, status=1)
        assert "private-input" not in result
        assert json.loads(result)["code"] in ("decision_unavailable", "invalid_draft")
    assert not steady.history()
    assert not book(tmp_path, "turn").history()
