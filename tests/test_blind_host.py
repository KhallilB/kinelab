import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

ORIGIN = "http://127.0.0.1:8000"


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from blind_host import demo

    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("<main>Pair</main>")
    with TestClient(
        demo(tmp_path, static),
        base_url=ORIGIN,
        client=("127.0.0.1", 4000),
        headers={"Origin": ORIGIN},
    ) as session:
        yield session


def test_synchronized_practice_uses_no_rating(browser):
    assert browser.get("/").text == "<main>Pair</main>"
    pair = browser.post("/stimulus", json={"token": "practice"}).json()
    assert set(pair) == {"left", "right", "fps"} and pair["fps"] == 30
    for side in ("left", "right"):
        assert len(pair[side]) == 60
        for pose in pair[side]:
            assert len(pose) == 15 and all(len(point) == 3 for point in pose)
            assert pose[11] == pair[side][0][11]
        assert pose[5][1] < pair[side][30][5][1]
    assert pair["left"] != pair["right"]
    assert (
        browser.post("/ratings", json={"token": "practice", "choice": "left"}).status_code
        == 403
    )
    assert browser.post("/resume").json()["saved_count"] == 0


def test_lost_acknowledgement_restores_only_committed_choice(browser):
    initial = browser.post("/resume").json()
    token = initial["next"]["token"]
    result = browser.post("/stimulus", json={"token": token})
    assert result.status_code == 200
    assert set(result.json()) == {"left", "right", "fps"}
    assert result.headers["cache-control"] == "no-store"
    choice = {"token": token, "choice": "right"}
    browser.post("/ratings", json=choice)
    after = browser.post("/resume").json()
    assert after["saved_count"] == 1 and after["next"] != initial["next"]
    assert browser.post("/ratings", json=choice).json()["saved_count"] == 1
    assert not any(k in json.dumps(after) for k in ("candidate", "source", "Bearer", "rater"))


def test_reject_foreign_or_unknown_requests(browser):
    for headers in (
        {"Origin": "http://localhost"},
        {"Host": "unknown"},
        {"Authorization": "x"},
    ):
        assert browser.post("/resume", headers=headers).status_code == 403
    assert browser.post("/stimulus", json={"token": "other"}).status_code == 403
    assert browser.post("/stimulus", json={"token": "practice", "key": 1}).status_code == 422
    assert browser.post("/resume").json()["saved_count"] == 0


def test_missing_static_asset_returns_not_found(browser):
    assert browser.get("/missing.js").status_code == 404


def test_unbuilt_site_stops_before_study_creation(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from blind_host import demo

    with pytest.raises(SystemExit, match="npm --prefix studio run build"):
        demo(tmp_path, tmp_path / "missing")
    assert not list(tmp_path.iterdir())
