import json
from pathlib import Path
from subprocess import run

EXAMPLES = Path(__file__).parents[2] / "examples"
EXPORTS = EXAMPLES / "exports"


def cli(folder, *args, expected=0):
    result = run(["kinelab", *args], check=False, cwd=folder, capture_output=True, text=True)
    assert result.returncode == expected, (result.stdout, result.stderr)
    return result.stdout


def ingest_args(project, mapping="profile"):
    profile = project if mapping == "profile" else f"{project}-{mapping}"
    return [
        "ingest",
        EXPORTS / f"{project}.csv",
        "--project",
        project,
        "--profile",
        EXPORTS / f"{profile}.toml",
        "--mapping",
        mapping,
        "--policy",
        EXPORTS / f"{project}.json",
        "--source",
        "measurements",
        "--split",
        "demo",
    ]


def test_conflicting_units_stop_both_callers_before_saving(tmp_path):
    args = ingest_args("robot", "conflict")
    message = cli(tmp_path, *args, expected=2)
    refusal = json.loads(cli(tmp_path, *args, "--json", expected=2))
    assert refusal["code"] == "unit_mismatch"
    assert (refusal["row"], refusal["field"]) == (2, "unit")
    assert " ".join(message.split()) == refusal["message"]
    assert not list(tmp_path.iterdir())


def test_two_approved_profiles_preserve_the_same_observations(tmp_path):
    travel = {"interval_id": "001", "metric_id": "travel", "unit": "m"}
    for project in ("locomotion", "robot"):
        args = ingest_args(project)
        preview = json.loads(cli(tmp_path, *args, "--json"))
        token = preview["preview_sha256"]
        cli(tmp_path, *args, "--apply", token)
        receipt = json.loads((tmp_path / f".imports-{project}" / f"{token}.json").read_text())
        assert [row["measurement"] for row in receipt["rows"]] == [
            {**travel, "seconds": "1/20", "value": "3/4"},
            {**travel, "seconds": "1/10", "value": "5/4"},
        ]


def test_shared_review_id_keeps_each_projects_question(tmp_path):
    for path, project, label in [
        (
            EXAMPLES / "workspaces/movement.toml",
            "movement",
            "Did the foot slide during the stop?",
        ),
        (EXAMPLES / "workspaces/layers.toml", "layers", "Loop seam"),
        (EXPORTS / "robot-workspace.toml", "robot", "Did the gripper slip?"),
    ]:
        preview = json.loads(cli(tmp_path, "workspace", path, "--json"))
        assert preview["schema"] == "workspace-v1" and preview["project"] == project
        assert preview["mode"] == "preview" and preview["operations"] == []
        assert [r["label"] for r in preview["reviews"] if r["id"] == "wrap"] == [label]
        text = " ".join(cli(tmp_path, "workspace", path).split())
        assert f"Project: {project}" in text and f"Review: {label} ID: wrap" in text
