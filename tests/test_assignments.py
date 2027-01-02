import json
import re
from collections import Counter
from dataclasses import replace
from runpy import run_path

import pytest

from kinelab.assignments import assign_trials

example = run_path("examples/blind_trials.py")
protocol, RUNS, RATERS = example["protocol"], example["RUNS"], example["RATERS"]


def issue(store, proposal, approved=None, receipts=RUNS):
    return assign_trials(
        store,
        proposal,
        approved_sha256=approved or proposal.protocol_sha256,
        receipt_ids=receipts,
    )


def test_reopen_keeps_each_raters_order_quotas_and_opposite_sides(tmp_path):
    proposal = protocol()
    saved = issue(tmp_path, proposal)
    reopened = issue(tmp_path, protocol())
    by_source = {}
    tokens = set()
    for rater in RATERS:
        trials = reopened.trials_for(rater)
        assert trials == saved.trials_for(rater)
        answers = reopened.answers_for(rater)
        assert answers == saved.answers_for(rater)
        assert Counter(a.example for a in answers) == Counter(proposal.examples)
        assert Counter(a.candidate_side for a in answers) == {"left": 3, "right": 3}
        for trial, answer in zip(trials, answers, strict=True):
            assert trial["token"] == answer.token
            by_source.setdefault(answer.example.source_sha256, set()).add(answer.candidate_side)
            payload = json.loads(json.dumps(trial))
            assert set(payload) == {"token", "left", "right"}
            for value in payload.values():
                assert re.fullmatch("[0-9a-f]{32}", value)
                assert value not in tokens
                tokens.add(value)
    assert all(sides == {"left", "right"} for sides in by_source.values())
    with pytest.raises(ValueError, match="unknown_rater"):
        reopened.trials_for("stranger")


def test_changed_assignment_cannot_reuse_approval_or_replace_saved_sequence(tmp_path):
    original = protocol()
    saved = issue(tmp_path, original)
    changed = replace(original, seed=43)
    with pytest.raises(ValueError, match="approval_mismatch"):
        issue(tmp_path, changed, original.protocol_sha256)
    with pytest.raises(ValueError, match="assignment_conflict"):
        issue(tmp_path, changed)
    assert issue(tmp_path, original) == saved


@pytest.mark.parametrize("receipts", [RUNS[::-1], ("other", RUNS[1]), (RUNS[0], "other")])
def test_both_verified_receipts_must_match_before_issue(tmp_path, receipts):
    with pytest.raises(ValueError, match="receipt_mismatch"):
        issue(tmp_path, protocol(), receipts=receipts)
    assert not list(tmp_path.iterdir())


def test_short_sample_does_not_issue_trials(tmp_path):
    draft = protocol()
    with pytest.raises(ValueError, match="unbalanced_sample"):
        issue(tmp_path, replace(draft, examples=draft.examples[:-1]))
    assert not list(tmp_path.iterdir())


def test_seed_replays_layout_without_reusing_client_tokens(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    first = issue(tmp_path, protocol())
    second = issue(other, protocol())
    for rater in RATERS:
        for a, b in zip(first.answers_for(rater), second.answers_for(rater), strict=True):
            assert (a.example, a.candidate_side) == (b.example, b.candidate_side)
            assert a.token != b.token


def test_damaged_token_cannot_silently_change_a_saved_trial(tmp_path):
    saved = issue(tmp_path, protocol())
    token = saved.trials_for(RATERS[0])[0]["token"]
    (path,) = tmp_path.glob(".assignments/*.json")
    damaged = path.read_text().replace(token, ("0" if token[0] != "0" else "1") + token[1:])
    path.write_text(damaged)
    with pytest.raises(ValueError, match="assignment_unavailable"):
        issue(tmp_path, protocol())
    assert path.read_text() == damaged


def test_concurrent_issuers_receive_one_saved_assignment(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(2)

    def start():
        ready.wait(timeout=5)
        return issue(tmp_path, protocol())

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(start)
        second = pool.submit(start)
        assert first.result() == second.result() == issue(tmp_path, protocol())


def test_run_substitution_needs_fresh_approval_even_if_current_receipts_match(tmp_path):
    original = protocol()
    changed = replace(original, candidate_run_id="other")
    with pytest.raises(ValueError, match="approval_mismatch"):
        issue(tmp_path, changed, original.protocol_sha256, (RUNS[0], "other"))
    assert not list(tmp_path.iterdir())


def test_receipt_project_named_assignments_can_share_a_study_id(tmp_path):
    from kinelab.publication import _project_directory, _receipt_path

    draft = protocol()
    project = _project_directory(tmp_path, "assignments")
    project.mkdir()
    receipt = _receipt_path(project, draft.study_id)
    receipt.write_bytes(b"reserved")
    saved = issue(tmp_path, draft)
    assert issue(tmp_path, draft) == saved
    assert receipt.read_bytes() == b"reserved"


def test_permitted_repeats_do_not_add_trials(tmp_path):
    draft = protocol()
    alias = replace(draft.examples[0], label="alternate")
    repeated = replace(
        draft,
        plan=replace(draft.plan, max_uses_per_source=2),
        examples=(*draft.examples, alias),
    )
    saved = issue(tmp_path, repeated)
    for rater in RATERS:
        assert Counter(a.example for a in saved.answers_for(rater)) == Counter(draft.examples)


def test_sample_shows_only_one_raters_opaque_trials():
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "examples/blind_trials.py"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    rows = json.loads(result.stdout)
    assert len(rows) == 6
    assert all(set(row) == {"token", "left", "right"} for row in rows)
    assert len({value for row in rows for value in row.values()}) == 18
    assert all(re.fullmatch("[0-9a-f]{32}", v) for row in rows for v in row.values())
