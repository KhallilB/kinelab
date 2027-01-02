import json

import pytest

from kinelab.context import ReviewConnection

EVIDENCE = """[[reviews.evidence]]
revision="run-a"
sample=20
unit="tick"
completeness="complete"
measurements=["drift"]
checks=["coverage", "balance"]
"""
LAUNCH = (
    """schema="review-launch-v1"
registry="projects.toml"
project="demo"
policy_version="v1"
selection="gap"
permitted_reviews=["gap", "later"]
providers=["coverage"]

[[reviews]]
id="gap"
label="Show all projects"
capability="coverage"
latest="run-a"
"""
    + EVIDENCE
    + """
[[reviews]]
id="later"
label="Check landing"
capability="coverage"
latest="missing"
evidence=[]

[[reviews]]
id="hidden"
label="Restricted"
capability="coverage"
latest="missing"
evidence=[]
"""
)


@pytest.fixture
def launch(tmp_path):
    (tmp_path / "projects.toml").write_text("""schema="projects-v1"
[projects.demo]
root="."
policy_version="v1"
capabilities=["coverage"]
[projects.other]
root="."
policy_version="v1"
capabilities=["coverage"]
""")
    path = tmp_path / "launch.toml"
    path.write_text(LAUNCH)
    return path


def test_connection_pins_approved_question_and_evidence_before_first_read(launch):
    connection = ReviewConnection(launch)
    later = EVIDENCE.replace("run-a", "run-b").replace("20", "30")
    launch.write_text(
        LAUNCH.replace('latest="run-a"', 'latest="run-b"').replace(EVIDENCE, EVIDENCE + later)
    )
    result = connection.get_review()
    assert result == {
        "schema": "review-v1",
        "status": "ready",
        "project": "demo",
        "selection": "gap",
        "question": "Show all projects",
        "turn_ref": result["turn_ref"],
        "evidence_revision": "run-a",
        "sample": 20,
        "unit": "tick",
        "completeness": "complete",
        "measurements": ["drift"],
        "checks": ["coverage", "balance"],
    }
    result["checks"].clear()
    assert connection.get_review()["checks"] == ["coverage", "balance"]
    fresh = ReviewConnection(launch).get_review()
    assert fresh["turn_ref"] != result["turn_ref"]
    assert fresh["sample"] == 30
    launch.write_text(launch.read_text().replace(EVIDENCE, ""))
    assert connection.get_review() == {"status": "unavailable"}


def test_overview_filters_before_paging_without_selecting_or_leaking_evidence(launch):
    connection = ReviewConnection(launch)
    page = connection.overview(limit=1)
    assert page == {
        "schema": "overview-v1",
        "status": "ready",
        "project": "demo",
        "reviews": [
            {
                "id": "gap",
                "label": "Show all projects",
                "capability": "coverage",
                "status": "ready",
                "actions": ["get_review"],
                "blockers": [],
            }
        ],
        "next_offset": 1,
        "list_id": page["list_id"],
    }
    blocked = connection.overview(status="blocked", limit=1)
    assert (
        blocked["reviews"]
        == connection.overview(offset=1)["reviews"]
        == [
            {
                "id": "later",
                "label": "Check landing",
                "capability": "coverage",
                "status": "blocked",
                "actions": [],
                "blockers": ["missing_evidence"],
            }
        ]
    )
    assert blocked["next_offset"] is None
    assert "Restricted" not in json.dumps(connection.overview())
    for args in ({"limit": 21}, {"limit": True}, {"offset": -1}, {"status": "other"}):
        assert connection.overview(**args) == {"status": "invalid_request"}


def test_scopes_never_expand_or_fall_back_to_another_review(launch):
    other = launch.with_name("other.toml")
    other.write_text(
        LAUNCH.replace('"demo"', '"other"').replace('["gap", "later"]', '["later"]')
    )
    limited = ReviewConnection(other)
    assert limited.overview()["project"] == "other"
    assert [row["id"] for row in limited.overview()["reviews"]] == ["later"]
    assert limited.get_review() == {"status": "unavailable"}
    other.write_text(other.read_text().replace('["later"]', '["gap", "later"]'))
    assert limited.get_review() == {"status": "unavailable"}
    connection = ReviewConnection(launch)
    launch.write_text(LAUNCH.replace('["gap", "later"]', "[]"))
    assert connection.overview()["reviews"] == []
    assert connection.get_review() == {"status": "unavailable"}


@pytest.mark.parametrize("change", ["sample=21", 'sample=20\npath="private"'])
def test_changed_or_invalid_evidence_cannot_reuse_the_turn(launch, change):
    connection = ReviewConnection(launch)
    launch.write_text(LAUNCH.replace("sample=20", change))
    assert connection.get_review() == {"status": "unavailable"}
    assert "get_review" not in json.dumps(connection.overview())


def test_policy_revocation_and_missing_launch_disclose_nothing(launch):
    connection = ReviewConnection(launch)
    registry = launch.with_name("projects.toml")
    registry.write_text(registry.read_text().replace('"v1"', '"v2"'))
    assert connection.get_review() == connection.overview() == {"status": "unavailable"}
    launch.unlink()
    assert ReviewConnection(launch).overview() == {"status": "unavailable"}


def test_short_export_offers_only_coverage(launch):
    launch.write_text(
        LAUNCH.replace('"complete"', '"incomplete"')
        .replace('["drift"]', "[]")
        .replace(', "balance"', "")
    )
    connection = ReviewConnection(launch)
    assert connection.get_review()["checks"] == ["coverage"]
    assert connection.overview()["reviews"][0]["blockers"] == ["incomplete_export"]


@pytest.mark.parametrize(
    "revoked",
    [
        LAUNCH.replace('["gap", "later"]', '["later"]'),
        LAUNCH.replace('providers=["coverage"]', "providers=[]"),
        LAUNCH.replace(', "balance"', ""),
        LAUNCH.replace('selection="gap"', 'selection="later"'),
    ],
)
def test_observed_revocation_requires_reconnection(launch, revoked):
    connection = ReviewConnection(launch)
    assert connection.get_review()["status"] == "ready"
    launch.write_text(revoked)
    assert "get_review" not in json.dumps(connection.overview())
    launch.write_text(LAUNCH)
    assert connection.get_review() == {"status": "unavailable"}


@pytest.mark.parametrize(
    "invalid",
    [
        LAUNCH.replace(EVIDENCE, EVIDENCE * 2),
        LAUNCH.replace('"complete"', '"incomplete"'),
        LAUNCH.replace('["drift"]', str(["drift"] * 17)),
        LAUNCH.replace('registry="projects.toml"', 'registry="../projects.toml"'),
    ],
)
def test_invalid_launch_stays_closed_after_repair(launch, invalid):
    launch.write_text(invalid)
    connection = ReviewConnection(launch)
    launch.write_text(LAUNCH)
    assert connection.get_review() == connection.overview() == {"status": "unavailable"}


@pytest.mark.parametrize("target", ["launch", "registry"])
def test_revocation_during_authorization_withholds_evidence(launch, monkeypatch, target):
    from kinelab.comparisons import context

    connection = ReviewConnection(launch)
    project = context.resolve_project
    projection = context.workspace_context

    def revoke_launch(*args, **kwargs):
        launch.write_text(LAUNCH.replace('["gap", "later"]', '["later"]'))
        return project(*args, **kwargs)

    def revoke_registry(*args, **kwargs):
        result = projection(*args, **kwargs)
        registry = launch.with_name("projects.toml")
        registry.write_text(registry.read_text().replace('["coverage"]', "[]"))
        return result

    if target == "launch":
        monkeypatch.setattr(context, "resolve_project", revoke_launch)
    else:
        monkeypatch.setattr(context, "workspace_context", revoke_registry)
    assert connection.get_review() == {"status": "unavailable"}


def test_revocation_before_next_page_keeps_remaining_questions_reachable(launch):
    connection = ReviewConnection(launch)
    first = connection.overview(limit=1)
    assert first["reviews"][0]["id"] == "gap"
    launch.write_text(LAUNCH.replace('["gap", "later"]', '["later"]'))
    second = connection.overview(offset=first["next_offset"], limit=1)
    assert [row["id"] for row in second["reviews"]] == ["later"]
    assert second["next_offset"] is None


def test_screen_and_command_show_same_allowed_choices(launch):
    import subprocess
    import sys

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "kinelab.context", str(launch), *args],
            text=True,
            capture_output=True,
            check=False,
        )

    page = run("--html", "--status", "blocked")
    assert page.returncode == 0 and "Check landing" in page.stdout
    assert "Show all projects" not in page.stdout and "Restricted" not in page.stdout
    assert "missing_evidence" in page.stdout and "run-a" not in page.stdout
    assert json.loads(run().stdout) == ReviewConnection(launch).overview()
    launch.write_text(launch.read_text().replace("Show all projects", "<b>Open</b>"))
    safe = run("--html")
    assert "&lt;b&gt;Open&lt;/b&gt;" in safe.stdout
    assert "get_review" in safe.stdout and "<b>Open</b>" not in safe.stdout
    launch.write_text("invalid")
    stopped = run()
    assert stopped.returncode == 2 and not stopped.stderr
    assert json.loads(stopped.stdout) == {"status": "unavailable"}


def test_next_cli_page_requires_the_same_question_list(launch):
    import subprocess
    import sys

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "kinelab.context", str(launch), "--limit", "1", *args],
            check=False,
            text=True,
            capture_output=True,
        )

    first = json.loads(run().stdout)
    assert first["next_offset"] == 1
    assert run("--offset", "1").returncode == 2
    more = ["--offset", "1", "--list-id", first["list_id"]]
    assert json.loads(run(*more).stdout)["reviews"][0]["id"] == "later"
    launch.write_text(LAUNCH.replace('["gap", "later"]', '["later"]'))
    stale = run(*more)
    assert stale.returncode == 2 and json.loads(stale.stdout) == {"status": "list_changed"}
    assert "Restart" in run(*more, "--html").stdout
    assert json.loads(run().stdout)["reviews"][0]["id"] == "later"


def test_list_id_tracks_available_actions_without_hidden_selections(launch):
    both = LAUNCH.replace('latest="missing"\nevidence=[]', 'latest="run-a"\n' + EVIDENCE, 1)

    def list_id(selection):
        launch.write_text(both.replace('selection="gap"', f'selection="{selection}"'))
        return ReviewConnection(launch).overview(limit=1)["list_id"]

    assert list_id("gap") != list_id("later")
    assert list_id("hidden") == list_id("absent")
