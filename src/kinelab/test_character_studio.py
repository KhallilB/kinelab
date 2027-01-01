import json
from fractions import Fraction

import pytest

from kinelab.context import ReviewConnection
from kinelab.events import Control
from kinelab.replay_view import replay


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("examples")
    from investigate import sample

    launch, binding, pending = sample(tmp_path / "inputs")
    connection = ReviewConnection(launch, measurements=binding)
    turn = connection.get_review()["turn_ref"]
    return (connection, pending, turn, pending.cite(connection, turn)), launch


def inspect(host, **options):
    from character_draft import courier

    from kinelab.character_studio import inspect_draft

    session, launch = host
    return inspect_draft(*session, courier(launch), **options)


def test_reset_restores_every_joint_without_moving_the_scene(host):
    session, launch = host
    files = {file: file.read_bytes() for file in launch.parent.rglob("*") if file.is_file()}
    source = replay(*session)
    first = inspect(host, step=-1)
    changed = inspect(host, saved=json.dumps(first["draft"]), change=("lean", 1))
    assert first["draft"]["seconds"] == changed["draft"]["seconds"] == "7/6"
    assert changed["draft"]["settings"] == {"lean": 1, "width": 0}
    before, after = first["frames"][0], changed["frames"][0]
    assert before["original"] == after["original"] != after["draft"]
    assert before["other"] == after["other"]
    assert before["candidate"] == after["candidate"] == source["frames"][0]["candidate"]
    restored = inspect(host, saved=json.dumps(changed["draft"]), reset=True)
    assert restored == first
    assert all(point["max_gap"] == 0 for point in restored["motion"]["joints"])
    assert replay(*session) == source
    assert all(file.read_bytes() == content for file, content in files.items())


def test_reopen_between_observations_then_step_into_protected_reach(host, tmp_path):
    first = inspect(host, change=("lean", 1), seconds=Fraction(5, 4))
    assert first["selection"] == {"seconds": "5/4", "sample": None, "bracket": [7, 8]}
    path = tmp_path / "local.json"
    path.write_text(json.dumps(first["draft"]))
    assert inspect(host, saved=path.read_text()) == first
    hold = inspect(host, saved=path.read_text(), step=1, change=("width", 1))
    assert hold["selection"] == {"seconds": "4/3", "sample": 8, "bracket": [8, 8]}
    left, reach, right = hold["frames"]
    assert reach["held"] == ["lean"] and reach["active"] == {"width": 1}
    assert reach["original"] == reach["draft"] and reach["reason"]
    assert all(f["active"]["lean"] == 1 for f in (left, right))
    head = hold["motion"]["joints"][2]
    before, at, after = head["samples"]
    assert before["gap"] == pytest.approx(0.148)
    assert at["gap"] == 0 and after["gap"] > 0
    assert all(s["draft_travel"] != s["reference_travel"] for s in (at, after))
    assert all(token in hold["text"] for token in ("7 → 8", "8 → 9", "head", "m", "15/15"))
    assert path.read_text() == json.dumps(first["draft"])


def test_reject_foreign_draft_and_expired_turn_without_replacing_prior(host):
    session, _ = host
    original = inspect(host)["draft"]
    assert set(original) == {
        "version",
        "window",
        "source",
        "evidence",
        "subject",
        "rig",
        "plan",
        "profile_revision",
        "evaluation_revision",
        "cited_seconds",
        "seconds",
        "settings",
    }
    saved = json.dumps(original)
    for invalid in (
        {"window": dict(original["window"], recording_id="recording-b")},
        {"evaluation_revision": "old"},
        {"subject": "other"},
        {"settings": {"lean": True, "width": 0}},
        {"camera": {}},
        {"command": "run"},
    ):
        with pytest.raises(ValueError, match="invalid_draft"):
            inspect(host, saved=json.dumps(original | invalid))
    session[1].grant_revision = lambda: None
    with pytest.raises(ValueError, match="replay_unavailable"):
        inspect(host, saved=saved, change=("lean", 1))
    assert json.loads(saved) == original


def test_reject_evaluator_moving_a_protected_hand(host):
    from dataclasses import replace

    from character_draft import courier

    from kinelab.character_studio import inspect_draft

    session, launch = host
    project = courier(launch)

    scratch = []

    def drift(tick, origin, settings):
        points, other = project.evaluate(tick, origin, settings)
        if settings.get("width"):
            points[5] = origin
        scratch[:] = points
        return scratch, other

    with pytest.raises(ValueError, match="protected_joint_changed"):
        inspect_draft(*session, replace(project, evaluate=drift), change=("width", 1))


def test_new_process_opens_the_saved_sample_and_never_overwrites_it(tmp_path):
    import subprocess
    import sys

    def run(*args):
        return subprocess.run(
            [sys.executable, "examples/character_draft.py", *args],
            text=True,
            capture_output=True,
            check=False,
        )

    path = tmp_path / "local.json"
    for args in (("--seconds", "1/0"), ("--open", path)):
        result = run(*args)
        assert result.returncode and "Traceback" not in result.stderr
    assert run("--lean", "1", "--seconds", "5/4", "--save", path).returncode == 0
    saved = path.read_bytes()
    reopened = run("--open", path, "--step", "1")
    assert (
        reopened.returncode == 0 and "4/3 s" in reopened.stdout and "lean 1" in reopened.stdout
    )
    assert run("--save", path).returncode != 0
    assert path.read_bytes() == saved


@pytest.mark.parametrize(
    ("mismatch", "error"),
    [
        ({"subject": "other"}, "replay_unavailable"),
        ({"source_id": "baseline"}, "replay_unavailable"),
        ({"source_kind": "other"}, "replay_unavailable"),
        (
            {
                "controls": (
                    Control(
                        source="width",
                        effects=("posture", "silhouette"),
                        warning="Both change.",
                    ),
                )
            },
            "unsupported_control",
        ),
    ],
)
def test_reject_wrong_source_or_unsupported_mapping(host, mismatch, error):
    from dataclasses import replace

    from character_draft import courier

    from kinelab.character_studio import inspect_draft

    session, launch = host
    project = courier(launch)
    interval = project.plan.intervals[0]
    wrong_profile = interval.profile.model_copy(update=mismatch)
    wrong_interval = interval.model_copy(update={"profile": wrong_profile})
    plan = project.plan.model_copy(update={"intervals": (wrong_interval,)})
    with pytest.raises(ValueError, match=error):
        inspect_draft(*session, replace(project, plan=plan), change=("width", 1))


def test_snapshot_matches_the_standalone_draft_at_every_sample(host):
    result = inspect(host, change=("lean", 1), seconds=Fraction(5, 4), include_samples=True)
    assert result["selection"]["sample"] is None
    assert len(result["samples"]) == 3
    for frame, sample in zip(result["frames"], result["samples"], strict=True):
        assert frame["seconds"] == sample["selection"]["seconds"]
        assert frame["sample"] == sample["selection"]["sample"]
        assert sample["draft"] == dict(result["draft"], seconds=frame["seconds"])
    reached = inspect(host, saved=json.dumps(result["draft"]), step=1)
    assert result["samples"][1] == {key: reached[key] for key in ("draft", "selection", "text")}
