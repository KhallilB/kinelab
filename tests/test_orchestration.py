import json
import os
import signal
import subprocess
import sys
import tomllib
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

import pytest

from kinelab.observations import (
    Measurement,
    ObservationPlan,
    ObservationRun,
    PlannedMetric,
    compare_observations,
)
from kinelab.pairing import Coverage
from kinelab.preview import Plan
from kinelab.receipt import parse_receipt, resolve_receipt
from kinelab.recovery import recover_sample


def _host(root):
    from test_recovery import sample

    def count_launch(event, args):
        if event == "subprocess.Popen" and args[0] == "/usr/bin/wc":
            with (root / "launches").open("a") as log:
                log.write("wc\n")

    sys.addaudithook(count_launch)
    service = sample(root)
    checkpoint = root / "job.json"
    if not checkpoint.exists():
        plan = service.preview()
        checkpoint.write_text(
            json.dumps(
                {
                    "job_id": "measure",
                    "approval": plan.fingerprint,
                    "plan": asdict(plan),
                    "state": "ready",
                }
            )
        )

    job = json.loads(checkpoint.read_bytes())
    fields = job["plan"]
    fields["expected_inputs"] = tuple(fields["expected_inputs"])
    result = recover_sample(
        service,
        Plan(**fields),
        store=root / "store",
        job_id=job["job_id"],
        is_approved=lambda key: key == job["approval"],
        host_state=lambda: job["state"],
    )
    assert result.state == "verified", result
    if job["state"] == "ready":
        checkpoint.write_text(json.dumps(job | {"state": "completed", "run_id": result.run_id}))
        os.kill(os.getpid(), signal.SIGKILL)
    assert result.run_id == job["run_id"]


def _cli(root, *args, exit_code=0):
    result = subprocess.run(
        ["kinelab", *args, "--json"], cwd=root, check=False, capture_output=True, timeout=10
    )
    assert result.returncode == exit_code, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def _saved(root):
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def _restart_and_verify(tmp_path):
    host = [sys.executable, __file__, tmp_path]
    stopped = subprocess.run(host, check=False, timeout=15)
    assert stopped.returncode == -signal.SIGKILL
    saved = _saved(tmp_path)
    (path,) = (tmp_path / "store").rglob("*.json")
    digest = sha256(path.read_bytes()).hexdigest()
    subprocess.run(host, check=True, timeout=15)
    assert (tmp_path / "launches").read_text().splitlines() == ["wc"]
    verification = _cli(
        tmp_path,
        "verify",
        path.relative_to(tmp_path),
        "--registry",
        "registry.toml",
        "--project",
        "demo",
        "--sha256",
        digest,
    )
    assert (verification["status"], verification["code"]) == ("verified", "digest_matched")
    receipt = parse_receipt(path.read_bytes())
    assert receipt.run_id == json.loads((tmp_path / "job.json").read_bytes())["run_id"]
    return receipt, saved


@pytest.mark.parametrize("window", ["synthetic-motion", "other"])
def test_restart_checks_exact_pairs_without_repeating_measurement(tmp_path, window):
    (tmp_path / "store").mkdir()
    (tmp_path / "synthetic-motion").write_bytes(b"demo")
    (tmp_path / "registry.toml").write_text(
        'schema = "projects-v1"\n[projects.demo]\nroot = "."\n'
        'policy_version = "v1"\ncapabilities = ["coverage"]\n'
    )
    evaluator = sha256(b'["/usr/bin/wc", "-c"]').hexdigest()
    baseline = tmp_path / "baseline.toml"
    baseline.write_text(
        'schema = "coverage-v1"\nsplit = "test"\n'
        f'dataset_sha256 = "{sha256(b"demo").hexdigest()}"\n'
        f'evaluator_sha256 = "{evaluator}"\nwindows = ["{window}"]\n'
    )

    receipt, saved = _restart_and_verify(tmp_path)
    plan, inventory = resolve_receipt(receipt, tmp_path, approved_project="demo")
    mismatch = window == "other"
    check = _cli(
        tmp_path,
        "preflight",
        receipt.plan.path,
        baseline,
        receipt.inventory.path,
        exit_code=int(mismatch),
    )
    assert check["expected"] == 1
    assert check["status"] == ("blocked" if mismatch else "matched")
    assert check["baseline"]["missing"] == check["baseline"]["unexpected"] == int(mismatch)

    context = {"project": receipt.project, "plan_sha256": receipt.plan.sha256}
    metric = {"metric_id": "byte-count", "unit": "1", "definition_sha256": evaluator}
    observations = ObservationPlan(
        **context,
        coverage=plan,
        metrics=(PlannedMetric(**metric, baseline_run_id="reference"),),
    )
    reference = ObservationRun(
        **context,
        run_id="reference",
        coverage=Coverage.model_validate(tomllib.loads(baseline.read_text())),
        rows=(Measurement(**metric, window_id=window, value=4),),
    )
    (output,) = receipt.outputs
    (actual_window,) = inventory.windows
    value = int((tmp_path / output.path).read_bytes())
    candidate = ObservationRun(
        **context,
        run_id=receipt.run_id,
        coverage=inventory,
        rows=(Measurement(**metric, window_id=actual_window, value=value),),
    )
    result = compare_observations(observations, (reference,), candidate)
    assert _saved(tmp_path) == saved
    if mismatch:
        assert (result.status, result.code) == ("blocked", "coverage_mismatch")
    else:
        assert result.status == "matched"
        (pair,) = result.deltas
        assert (pair.metric_id, pair.window_id, pair.delta) == (
            "byte-count",
            "synthetic-motion",
            0,
        )


if __name__ == "__main__":
    _host(Path(sys.argv[1]))
