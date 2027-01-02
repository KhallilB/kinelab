import json
import tomllib
from csv import DictReader
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from subprocess import run

import pytest

from kinelab.admission import Admission, AdmissionError, Policy, Source
from kinelab.citations import Claim, ClaimManifest, check_claims
from kinelab.observed_motion import MotionObservation, Timebase, normalize_observation
from kinelab.pairing import Coverage
from kinelab.snapshot import capture

EXAMPLES = Path(__file__).parents[1] / "examples"
MOVEMENT_PIN = "4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864"
ROBOT_SOURCE = Source(
    id="synthetic-robot-sensor",
    sha256="c17b7cab1c8cf00bbf65a290fff1a877c8f050976c0cc13976c35efbe08c35c5",
    purposes=frozenset({"review"}),
    participants=frozenset({"arm"}),
    split="demo",
    parents=(),
)


def _robot_receipt(root, source_id=ROBOT_SOURCE.id):
    def artifact(name, contents):
        (root / name).write_text(contents, encoding="utf-8")
        return {"id": name, **capture(root, name).model_dump()}

    paths = {ROBOT_SOURCE.id: root / "motion.json"}
    policy = Policy("demo-v1", frozenset({"arm"}), (ROBOT_SOURCE,))
    gate = Admission(lambda: policy, lambda name: sha256(paths[name].read_bytes()).hexdigest())
    approved = gate.approve((source_id,), "review", "demo")
    (data,) = gate.use(approved, lambda name: paths[name].read_bytes())
    motion = MotionObservation.model_validate_json(data)
    (metric,) = motion.metadata.metrics
    dataset = {
        "id": "motion",
        "path": paths[source_id].name,
        "size": len(data),
        "sha256": ROBOT_SOURCE.sha256,
    }
    evaluator = artifact("scoring.txt", "Read the handoff grip force in newtons.\n")
    coverage = (
        'schema = "coverage-v1"\n'
        'split = "demo"\n'
        f'dataset_sha256 = "{dataset["sha256"]}"\n'
        f'evaluator_sha256 = "{evaluator["sha256"]}"\n'
    )
    receipt = {
        "schema": "run-receipt-v1",
        "run_id": "stop-01",
        "project": "robot",
        "dataset": dataset,
        "evaluator": evaluator,
        "code": artifact(
            "measure.txt", "Record the handoff grip force from the synthetic sensor.\n"
        ),
        "policy": artifact("policy.txt", "Synthetic teaching evidence.\n"),
        "environment_lock": artifact("environment.txt", "No tool dependencies.\n"),
        "seed": 0,
        "invocation": {"entrypoint": "measure", "arguments": []},
        "inputs": [],
        "outputs": [
            artifact("result.csv", f"window,{metric.metric_id}_{metric.unit}\nstop,8\n")
        ],
        "plan": artifact("plan.toml", coverage + 'windows = ["stop"]\n'),
        "inventory": artifact(
            "inventory.toml", coverage + f'windows = ["{motion.metadata.interval_id}"]\n'
        ),
        "model": {"kind": "absent"},
    }
    receipt_bytes = json.dumps(receipt).encode("utf-8")
    receipt_pin = sha256(receipt_bytes).hexdigest()
    (root / "receipt.json").write_bytes(receipt_bytes)
    return motion, receipt_pin


@pytest.fixture
def transfer(tmp_path):
    movement = copytree(EXAMPLES / "verified-run", tmp_path / "movement")
    robot_fixture = EXAMPLES / "robot-transfer"
    assert (robot_fixture / "motion.json").is_file(), "Robot transfer evidence is missing"
    robot = copytree(robot_fixture, tmp_path / "robot")
    motion, robot_pin = _robot_receipt(robot)
    registry = tmp_path / "projects.toml"
    registry.write_text(
        """schema = "projects-v1"

[projects.movement]
root = "movement"
policy_version = "demo-v1"
capabilities = ["coverage"]

[projects.robot]
root = "robot"
policy_version = "demo-v1"
capabilities = ["coverage"]
""",
        encoding="utf-8",
    )
    return movement, robot, motion, registry, robot_pin


def _cli(cwd, exit_code, *arguments):
    result = run(
        ["kinelab", *arguments, "--json"],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.stderr == ""
    assert result.returncode == exit_code, result.stdout
    return json.loads(result.stdout)


def _preflight(root, exit_code, plan, baseline, candidate):
    return _cli(root, exit_code, "preflight", plan, baseline, candidate)


def _verify(registry, project, digest, exit_code):
    return _cli(
        registry.parent,
        exit_code,
        "verify",
        "receipt.json",
        "--registry",
        str(registry),
        "--project",
        project,
        "--sha256",
        digest,
    )


def _handoff_report(value="8", unit="N"):
    claim = Claim(
        target="table.1",
        window="stop",
        metric="grip_force",
        value=value,
        unit=unit,
        cohort="demo",
        places=0,
    )
    return ClaimManifest(receipt="receipt.json", output_id="result.csv", claims=(claim,))


@pytest.mark.parametrize(
    "value, unit, fields",
    [("8", "N", []), ("9", "N", ["value"]), ("8", "n", ["unit"])],
)
def test_robot_handoff_claim_matches_saved_result(transfer, value, unit, fields):
    _, robot, _, _, robot_pin = transfer
    report = _handoff_report(value, unit)
    result = check_claims(report, robot, approved_project="robot", receipt_sha256=robot_pin)
    assert result.code == ("claim_mismatch" if fields else "claims_verified")
    assert [issue.field for issue in result.mismatches] == fields


def test_robot_handoff_claim_requires_its_original_evidence(transfer):
    _, robot, _, _, robot_pin = transfer
    report = _handoff_report()
    swapped = check_claims(report, robot, approved_project="robot", receipt_sha256=MOVEMENT_PIN)
    assert swapped.code == "receipt_digest_mismatch"

    output = robot / "result.csv"
    output.write_bytes(output.read_bytes().replace(b"_N", b"_n"))
    edited = check_claims(report, robot, approved_project="robot", receipt_sha256=robot_pin)
    assert (edited.status, edited.code) == ("blocked", "stale_input")


def test_both_project_roots_verify_colliding_run_ids_and_match_coverage(transfer):
    movement, robot, motion, registry, robot_pin = transfer
    pins = {"movement": MOVEMENT_PIN, "robot": robot_pin}
    for project, root in (("movement", movement), ("robot", robot)):
        receipt = (root / "receipt.json").read_bytes()
        assert json.loads(receipt)["run_id"] == "stop-01"
        assert _verify(registry, project, pins[project], 0)["code"] == "digest_matched"
        result = _preflight(root, 0, "plan.toml", "inventory.toml", "inventory.toml")
        assert result["status"] == "matched"
        assert result["expected"] == 1
        assert result["baseline"]["missing"] == result["candidate"]["missing"] == 0

    destination = Timebase(numerator=1, denominator=30_000)
    movement_receipt = json.loads((movement / "receipt.json").read_bytes())
    with (movement / movement_receipt["dataset"]["path"]).open(
        newline="", encoding="utf-8"
    ) as source:
        (measurement,) = DictReader(source)
    assert int(measurement["heel_drift_mm"]) == 3
    # The verified CSV supplies the stop row. Its clock and frame are declared here.
    gait_motion = MotionObservation.model_validate(
        {
            "metadata": {
                "source_id": "synthetic-frames",
                "recording_id": "gait-stop",
                "interval_id": measurement["window"],
                "coordinate_frame": {
                    "frame_id": "stage",
                    "origin": "stage-center",
                    "axes": ("right", "up", "forward"),
                    "handedness": "right",
                    "length_unit": "m",
                },
                "action": {"kind": "stop", "actor_id": "figure"},
                "metrics": ({"metric_id": "heel_drift", "unit": "mm"},),
            },
            "timebase": {"numerator": 1001, "denominator": 30_000},
            "start_tick": 30,
            "end_tick": 36,
            "events": ({"event_id": "heel-contact", "tick": 33},),
        }
    )
    for root, source, expected in (
        (movement, gait_motion, ([("heel-contact", 33_033)], "stage", "m", "mm")),
        (robot, motion, ([("grip", 270), ("release", 330)], "robot-base", "mm", "N")),
    ):
        coverage = Coverage.model_validate(tomllib.loads((root / "plan.toml").read_text()))
        mapped = normalize_observation(source, coverage, destination)
        frame = mapped.metadata.coordinate_frame
        assert (
            [(event.event_id, event.tick) for event in mapped.events],
            frame.frame_id,
            frame.length_unit,
            mapped.metadata.metrics[0].unit,
        ) == expected
        assert mapped.metadata.interval_id == "stop"

    assert motion.metadata.action.kind == "handoff"

    assert _verify(registry, "robot", pins["movement"], 1)["code"] == "receipt_digest_mismatch"
    (robot / "receipt.json").write_bytes((movement / "receipt.json").read_bytes())
    assert _verify(registry, "robot", pins["movement"], 2)["code"] == "invalid_receipt"


def test_preflight_uses_inventory_evidence_even_when_window_ids_collide(transfer):
    movement, robot, _, _, _ = transfer
    result = _preflight(movement, 1, "plan.toml", "inventory.toml", robot / "inventory.toml")
    assert result["status"] == "blocked"
    assert result["expected"] == 1
    assert result["candidate"] == {
        "missing": 0,
        "unexpected": 0,
        "changed": ["dataset_sha256", "evaluator_sha256"],
    }

    (robot / "inventory.toml").write_bytes((movement / "inventory.toml").read_bytes())
    result = _preflight(movement, 0, "plan.toml", "inventory.toml", robot / "inventory.toml")
    assert result["status"] == "matched"


def test_existing_locomotion_example_counts_the_missing_stop():
    demo = EXAMPLES / "locomotion-demo"
    result = _preflight(demo, 1, "plan.toml", "baseline.toml", "partial.toml")
    assert result["status"] == "blocked"
    assert result["expected"] == 3
    assert result["baseline"]["missing"] == 0
    assert result["candidate"]["missing"] == 1


@pytest.mark.parametrize(
    "before, after",
    [
        ("synthetic-robot-sensor", "unapproved-robot-sensor"),
        ('"kind": "handoff"', '"kind": "stop"'),
        ('"event_id": "release"', '"event_id": "brake"'),
    ],
)
def test_changed_robot_source_is_refused_before_a_receipt_can_be_written(
    transfer, before, after
):
    _, robot, _, _, _ = transfer
    source = robot / "motion.json"
    original = source.read_text(encoding="utf-8")
    changed = original.replace(before, after)
    assert changed != original
    (robot / "receipt.json").unlink()
    source.write_text(changed, encoding="utf-8")

    with pytest.raises(AdmissionError, match="stale_input"):
        _robot_receipt(robot)

    assert not (robot / "receipt.json").exists()


def test_unapproved_source_id_is_refused_before_a_receipt_can_be_written(transfer):
    _, robot, _, _, _ = transfer
    (robot / "receipt.json").unlink()

    with pytest.raises(AdmissionError, match="unknown_source"):
        _robot_receipt(robot, source_id="unapproved-robot-sensor")

    assert not (robot / "receipt.json").exists()
