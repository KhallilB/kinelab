import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from kinelab.assignments import AssignmentProtocol, assign_trials
from kinelab.balance import Example, Quota, Stratum, StudyPlan

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from kinelab.ratings import rating_app

ORIGIN = "http://127.0.0.1:8000"


def assignments(store):
    turn = Stratum("lead", "turn", "subject")
    plan = StudyPlan((Quota(turn, 1, 1),), 1, 0, 0, "exact")
    examples = tuple(
        Example(turn, group, str(i) * 64, 1, group)
        for i, group in enumerate(("study", "control"))
    )
    runs = ("baseline", "candidate")
    protocol = AssignmentProtocol("sample", plan, examples, ("a", "b"), 1, *runs)
    return assign_trials(
        store, protocol, approved_sha256=protocol.protocol_sha256, receipt_ids=runs
    )


def client(app, rater="a", peer="127.0.0.1"):
    return TestClient(
        app,
        base_url=ORIGIN,
        client=(peer, 5500),
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {app.state.sessions[rater]}"},
    )


@pytest.fixture
def study(tmp_path):
    return tmp_path / "ratings.sqlite", assignments(tmp_path)


def test_lost_reply_retry_and_resume_after_reopening(study):
    path, assigned = study
    first, second = assigned.trials_for("a")
    initial = client(rating_app(*study))
    assert initial.post("/resume").json() == {
        "status": "ready",
        "saved_count": 0,
        "next": first,
    }
    body = {"token": first["token"], "choice": "right"}
    initial.post("/ratings", json=body)
    reopened = client(rating_app(path, assignments(path.parent)))
    assert reopened.post("/resume").json()["next"] == second
    assert reopened.post("/ratings", json=body).json() == {
        **body,
        "status": "saved",
        "saved_count": 1,
        "next": second,
    }
    final = reopened.post("/ratings", json={"token": second["token"], "choice": "left"})
    assert final.json()["next"] is None
    assert final.json()["saved_count"] == 2
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM ratings").fetchone() == (2,)


def test_racing_choices_keep_one_winner_and_refuse_other_session(study):
    app = rating_app(*study)
    token = study[1].trials_for("a")[0]["token"]
    ready = Barrier(2)

    def submit(choice):
        with client(app) as browser:
            ready.wait(timeout=5)
            return browser.post("/ratings", json={"token": token, "choice": choice})

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, ["left", "right"]))
    assert sorted(response.status_code for response in replies) == [200, 409]
    winner = next(response.json() for response in replies if response.status_code == 200)
    body = {"token": token, "choice": winner["choice"]}
    other = client(app, "b")
    assert other.post("/ratings", json=body).status_code == 403
    assert other.post("/resume").json()["saved_count"] == 0
    assert client(rating_app(*study)).post("/ratings", json=body).json() == winner


def test_reject_out_of_order_and_invalid_choices_without_echoing_input(study):
    browser = client(rating_app(*study))
    first, second = study[1].trials_for("a")
    body = {"token": first["token"], "choice": "left"}
    for change in ({"choice": "private"}, {"rater": "private"}, {"token": second["token"]}):
        reply = browser.post("/ratings", json=body | change)
        assert reply.status_code in (409, 422)
        assert "private" not in reply.text
    assert browser.post("/resume").json()["saved_count"] == 0


def test_only_local_browser_with_current_session_can_read_or_write(study):
    app = rating_app(*study)
    browser = client(app)
    for route in ("/resume", "/ratings"):
        for headers in (
            {"Host": "elsewhere"},
            {"Origin": "null"},
            {"Authorization": "Bearer stale"},
        ):
            assert browser.post(route, headers=headers).status_code == 403
        assert client(app, peer="192.0.2.2").post(route).status_code == 403


def test_same_protocol_with_reissued_trial_tokens_cannot_reopen_ratings(study, tmp_path):
    rating_app(*study)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="assignment_mismatch"):
        rating_app(study[0], assignments(other))


def test_failed_write_never_acknowledges_or_advances(study):
    path, assigned = study
    browser = client(rating_app(*study))
    trial = assigned.trials_for("a")[0]
    body = {"token": trial["token"], "choice": "right"}
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TRIGGER interrupt AFTER INSERT ON ratings
            BEGIN SELECT RAISE(ABORT, 'private storage error'); END""")
        reply = browser.post("/ratings", json=body)
        assert reply.status_code == 503
        assert reply.json() == {"detail": "resume_required"}
        assert browser.post("/resume").json()["next"] == trial
        db.execute("DROP TRIGGER interrupt")
    assert browser.post("/ratings", json=body).json()["saved_count"] == 1


def test_duplicate_choices_are_ambiguous(study):
    browser = client(rating_app(*study))
    token = study[1].trials_for("a")[0]["token"]
    body = '{"token":"' + token + '","choice":"left","choice":"right"}'
    assert browser.post("/ratings", content=body).status_code == 422
    assert browser.post("/resume").json()["saved_count"] == 0


def test_session_withdrawn_during_upload_cannot_save(study):
    app = rating_app(*study)
    browser = client(app)
    token = study[1].trials_for("a")[0]["token"]

    def upload():
        del app.state.sessions["a"]
        yield ('{"token":"' + token + '","choice":"left"}').encode()

    reply = browser.post("/ratings", content=upload())
    assert reply.status_code == 403
    assert client(rating_app(*study)).post("/resume").json()["saved_count"] == 0


def test_session_rotated_while_acquiring_write_lock_cannot_save(study, monkeypatch):
    app = rating_app(*study)
    browser = client(app)
    token = study[1].trials_for("a")[0]["token"]
    connect = sqlite3.connect

    def rotate(statement):
        if statement == "BEGIN IMMEDIATE":
            app.state.sessions["a"] = "replacement"

    def traced(path):
        db = connect(path)
        db.set_trace_callback(rotate)
        return db

    monkeypatch.setattr(sqlite3, "connect", traced)
    reply = browser.post("/ratings", json={"token": token, "choice": "right"})
    assert reply.status_code == 403
    assert client(app).post("/resume").json()["saved_count"] == 0
