from dataclasses import replace

import pytest

from kinelab.context import ReviewConnection
from kinelab.replay_view import replay


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "inputs")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    citation = pending.cite(connection, turn)
    return connection, pending, turn, citation


def test_reopen_verified_pair_without_a_renderer(session):
    report = replay(*session)
    assert report["window"] == session[-1]["window"]
    _, current, later = report["frames"]
    assert current["sample"] == 8 and current["seconds"] == "4/3"
    assert current["baseline"]["object"] == [3, 1, 0]
    assert current["candidate"]["object"] == [4, 1, 0]
    assert current["distance"] == 1 and report["unit"] == "m"
    assert later["candidate"]["layers"]["back"] is None
    assert replay(*session, selection=later["selection"])["sample"] == 9
    assert session[1].selection == 9


@pytest.mark.parametrize(
    "mode", ["project", "revision", "turn", "rater", "sample", "clock", "regrant", "stale"]
)
def test_refuse_wrong_frame_or_expired_access(session, mode, tmp_path):
    connection, pending, turn, citation = session
    selection = None
    if mode in ("project", "revision"):
        citation["window"][mode] = "other"
    elif mode == "turn":
        turn = "other"
    elif mode == "sample":
        selection = "0" * 64
    elif mode == "stale":
        (tmp_path / "inputs" / "stop-02-export").write_bytes(b"changed")
    elif mode == "regrant":
        revisions = iter(range(100))
        pending.grant_revision = lambda: next(revisions)
    elif mode == "rater":
        pending.inspection = replace(
            pending.inspection,
            incidents=replace(pending.inspection.incidents, can_inspect=lambda _: False),
        )
    else:
        full = pending.inspection
        pack = full.load(full.incidents.window)
        pack.candidate.observations.clear()
        pending.inspection = replace(full, load=lambda _: pack)
    with pytest.raises(ValueError, match="replay_unavailable"):
        replay(connection, pending, turn, citation, selection=selection)


@pytest.mark.parametrize("change", ["turn", "incomplete"])
def test_final_grant_cannot_change_evidence_or_revoke_turn(session, change, tmp_path):
    connection, pending, *_ = session
    reads = 0
    last = None

    def revision():
        nonlocal reads
        reads += 1
        if reads == last:
            if change == "turn":
                launch = tmp_path / "inputs" / "launch.toml"
                launch.write_text(launch.read_text().replace("movement", "other"))
                connection.get_review()
            else:
                pending.incomplete = replace(pending.incomplete)
        return 0

    pending.grant_revision = revision
    replay(*session)
    last, reads = reads, 0
    with pytest.raises(ValueError, match="replay_unavailable"):
        replay(*session)
    assert reads == last


@pytest.mark.parametrize("arguments", [["0" * 64], ["wrong", "extra"]])
def test_unavailable_selection_explains_retry_without_a_traceback(arguments):
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "examples/replay.py", *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert not result.stdout
    assert result.stderr == "replay_unavailable — reopen the citation and try again.\n"
