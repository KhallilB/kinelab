from dataclasses import replace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient


@pytest.fixture
def host(monkeypatch):
    monkeypatch.syspath_prepend("examples")
    import identify

    return identify


def test_incomplete_action_or_swapped_roster_never_assigns(tmp_path, host):
    plan = host.protocol()
    swapped = replace(plan, examples=plan.examples[::-1])
    for design in (swapped, replace(plan, examples=plan.examples[:-1])):
        with pytest.raises(ValueError):
            host.launch(tmp_path, design)
    assert not list(tmp_path.iterdir())


def test_role_limits_and_saved_answer(tmp_path, host):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("Practice")
    origin = "http://127.0.0.1:8017"

    def browser():
        return TestClient(
            host.demo(tmp_path, site),
            base_url=origin,
            headers={"Origin": origin},
            client=("127.0.0.1", 4521),
        )

    with browser() as session:
        for path in ("/answers", "/ratings", "/inspect"):
            assert session.post(path).status_code == 404
        assert (
            session.post("/identify", headers={"Authorization": "operator"}).status_code == 403
        )
        assert session.post("/identify", headers={"Origin": "null"}).status_code == 403
        practice = session.post("/identify", json={}).json()
        assert practice["token"] == "practice"
        body = {"token": "practice", "choice": practice["labels"][0]}
        assert session.post("/identify", json=body).status_code == 200
        trial = session.post("/identify", json={}).json()
        assert set(trial) == {"token", "count", "labels", "pair"}
        assert len(set(trial["labels"])) == 6
        assert set(trial["pair"]) == {"left", "right", "fps"}
        vote = {"token": trial["token"], "choice": trial["labels"][1]}
        for invalid in ("unknown", "other", True):
            assert (
                session.post("/identify", json={**vote, "choice": invalid}).status_code == 422
            )
        assert session.post("/identify", json=vote).status_code == 200
    with browser() as session:
        assert session.post("/identify", json={}).json()["count"] == 1
        assert session.post("/identify", json=vote).status_code == 409
    assert (
        host.responses(tmp_path, host.launch(tmp_path, host.protocol()))[0].label
        == vote["choice"]
    )


@pytest.mark.parametrize("change", ["action", "roster"])
def test_demo_refuses_changed_sample_before_assignment(tmp_path, host, monkeypatch, change):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("practice")
    if change == "action":
        original = host.pair

        def missing(*args):
            clip = original(*args)
            del clip["right"]
            return clip

        monkeypatch.setattr(host, "pair", missing)
    else:
        monkeypatch.setattr(host, "LABELS", host.LABELS[::-1])
    with pytest.raises(ValueError, match="roster_mismatch"):
        host.demo(tmp_path, site)
    assert not (tmp_path / ".assignments").exists()


def test_whole_session_balances_options_and_preserves_abstentions(tmp_path, host):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("practice")
    origin = "http://127.0.0.1:8017"
    with TestClient(
        host.demo(tmp_path, site),
        base_url=origin,
        headers={"Origin": origin},
        client=("127.0.0.1", 4521),
    ) as session:

        def post(body):
            return session.post("/identify", json=body)

        assert post({"token": "practice", "choice": None}).status_code == 200
        assert post({"reference": "Ash"}).status_code == 422
        orders = []
        for count in range(12):
            sample = post({}).json()
            assert sample["count"] == count
            orders.append(sample["labels"])
            clip = sample["pair"]
            assert clip["fps"] == 30 and len(clip["left"]) == len(clip["right"]) == 60
            assert clip["left"][0] == clip["right"][0]
            assert clip["left"][30][5][1] > clip["left"][0][5][1]
            assert clip["right"][15][0][1] < clip["right"][0][0][1]
            assert post({"token": sample["token"], "choice": None}).status_code == 200
        assert post({}).json() == {"count": 12, "token": None}
        for position in zip(*orders, strict=True):
            assert sorted(position) == sorted(host.LABELS * 2)
    rows = host.responses(tmp_path, host.launch(tmp_path, host.protocol()))
    assert len(rows) == 12 and all(row.label is None for row in rows)


@pytest.mark.parametrize("variation", [0, 1, -1])
def test_every_reference_and_scored_action_required(tmp_path, host, monkeypatch, variation):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("practice")
    original = host.pair

    def missing(label, version=0):
        clip = original(label, version)
        if label == "Oak" and version == variation:
            del clip["right"]
        return clip

    monkeypatch.setattr(host, "pair", missing)
    with pytest.raises(ValueError, match="roster_mismatch"):
        host.demo(tmp_path, site)
    assert not (tmp_path / "order").exists()
    assert not (tmp_path / ".assignments").exists()


def test_frozen_arms_cannot_approve_themselves_at_import(tmp_path, host, monkeypatch):
    from runpy import run_path

    import reach

    original = reach.pose

    def frozen(frame, delay, bend):
        points = original(frame, delay, bend)
        points[3:9] = original(0, delay, bend)[3:9]
        return points

    monkeypatch.setattr(reach, "pose", frozen)
    fresh = run_path(host.__file__)
    with pytest.raises(ValueError, match="roster_mismatch"):
        fresh["launch"](tmp_path, fresh["protocol"]())
    assert not list(tmp_path.iterdir())
