import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from sqlite3 import OperationalError
from traceback import format_exception

import pytest

from kinelab.admission import AdmissionError, Policy, Source
from kinelab.preview import ExperimentPreview, PreviewError
from kinelab.projects import Selection
from kinelab.snapshot import capture


@pytest.fixture
def context(tmp_path):
    root = tmp_path / "synthetic-project-root"
    root.mkdir()
    path = root / "synthetic-motion"
    path.write_bytes(b"synthetic motion")
    source = Source(
        id="synthetic-motion",
        sha256=capture(root, "synthetic-motion").sha256,
        purposes=frozenset({"synthetic-measurement"}),
        participants=frozenset({"synthetic-participant"}),
        split="test",
        parents=(),
    )
    current = {
        "selection": Selection("synthetic-project", "coverage", root, "v1"),
        "policy": Policy("v1", source.participants, (source,)),
    }

    def identify(selection, source_id):
        before_identify = current.get("before_identify")
        if before_identify is not None:
            before_identify()
        return capture(selection.root, source_id).sha256

    service = ExperimentPreview(
        lambda: current["selection"],
        lambda selection: current["policy"],
        identify,
    )
    return service, current, path


def test_preview_exposes_scope_and_cancel_without_writing_or_launching(context, monkeypatch):
    service, _, path = context

    def forbidden(*args, **kwargs):
        pytest.fail("preview launched a worker")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    before = {item.name: item.read_bytes() for item in path.parent.iterdir()}
    plan = service.preview()
    display = asdict(plan)
    assert display["action"] == "synthetic-measurement-v1"
    assert display["expected_inputs"] == ("synthetic-motion",)
    assert display["policy"] == "synthetic-measurement"
    assert display["workload"] == "small-cpu"
    assert display["output_class"] == "measurement"
    assert display["cancellation"] == "discard-preview"
    assert str(path.parent) not in repr(display)
    assert "synthetic-participant" not in repr(display)
    assert "synthetic-project" not in repr(display)
    del plan
    assert {item.name: item.read_bytes() for item in path.parent.iterdir()} == before


def test_admitted_preview_is_not_operator_approval(context):
    service, _, _ = context
    plan = service.preview()
    with pytest.raises(PreviewError, match="^approval_required$"):
        service.validate_execution(plan, lambda fingerprint: False)

    approvals = {plan.fingerprint}
    handle = service.validate_execution(plan, approvals.__contains__)
    assert handle.plan == plan
    assert handle.inventory.required == ("synthetic-motion",)


def test_changed_policy_invalidates_approval_even_without_revision_change(context):
    service, current, _ = context
    plan = service.preview()
    approvals = {plan.fingerprint}
    policy = current["policy"]
    current["policy"] = replace(
        policy, participants=policy.participants | {"another-synthetic-participant"}
    )

    assert service.preview().fingerprint != plan.fingerprint
    with pytest.raises(PreviewError, match="^stale_plan$"):
        service.validate_execution(plan, approvals.__contains__)


def test_changed_bytes_invalidate_approval_before_any_runner(context):
    service, _, path = context
    plan = service.preview()
    path.write_bytes(b"altered synthetic motion")
    with pytest.raises(AdmissionError, match="^stale_input$"):
        service.validate_execution(plan, {plan.fingerprint}.__contains__)


@pytest.mark.parametrize("change", ["root", "project", "policy_version"])
def test_same_bytes_in_a_changed_selection_need_new_approval(context, change):
    service, current, path = context
    plan = service.preview()
    new_root = path.parent.with_name("another-synthetic-root")
    new_root.mkdir()
    (new_root / path.name).write_bytes(path.read_bytes())
    replacement = {
        "root": new_root,
        "project": "another-synthetic-project",
        "policy_version": "v2",
    }[change]
    current["selection"] = replace(current["selection"], **{change: replacement})
    with pytest.raises(PreviewError, match="^stale_plan$"):
        service.validate_execution(plan, {plan.fingerprint}.__contains__)


def test_coverage_access_without_measurement_purpose_is_refused(context):
    service, current, _ = context
    policy = current["policy"]
    source = replace(policy.sources[0], purposes=frozenset({"review"}))
    current["policy"] = replace(policy, sources=(source,))
    with pytest.raises(AdmissionError, match="^restricted_purpose$"):
        service.preview()


def test_operator_revocation_during_revalidation_refuses_handle(context):
    service, current, _ = context
    plan = service.preview()
    approvals = {plan.fingerprint}
    current["before_identify"] = approvals.clear
    with pytest.raises(PreviewError, match="^approval_required$"):
        service.validate_execution(plan, approvals.__contains__)


def test_only_explicit_true_from_an_approval_provider_grants_approval(context):
    service, _, _ = context
    plan = service.preview()
    with pytest.raises(PreviewError, match="^approval_required$"):
        service.validate_execution(plan)
    for provider in (None, lambda fingerprint: 1, lambda fingerprint: "true"):
        with pytest.raises(PreviewError, match="^approval_required$"):
            service.validate_execution(plan, provider)


@pytest.mark.parametrize("error_type", [OSError, RuntimeError, OperationalError])
def test_approval_provider_failures_do_not_expose_details(context, error_type):
    service, _, _ = context
    plan = service.preview()

    def unavailable(fingerprint):
        raise error_type("synthetic private provider detail")

    with pytest.raises(PreviewError, match="^approval_unavailable$") as error:
        service.validate_execution(plan, unavailable)
    assert "synthetic private provider detail" not in "".join(format_exception(error.value))


@pytest.mark.parametrize(
    ("missing", "code"),
    [
        ("select", "project_unavailable"),
        ("load_policy", "unavailable_policy"),
        ("identify", "unavailable_input"),
    ],
)
def test_missing_providers_fail_with_bounded_errors(missing, code):
    providers = {
        "select": lambda: pytest.fail("preview called a provider without complete setup"),
        "load_policy": lambda selection: pytest.fail("preview called a provider without setup"),
        "identify": lambda selection, source: pytest.fail(
            "preview called an unexpected provider"
        ),
    }
    del providers[missing]
    with pytest.raises(PreviewError, match=f"^{code}$"):
        ExperimentPreview(**providers)
    with pytest.raises(PreviewError, match=f"^{code}$"):
        ExperimentPreview(**providers, **{missing: None})


@pytest.mark.parametrize("error_type", [OperationalError, TypeError])
@pytest.mark.parametrize(
    ("provider", "expected_type", "code"),
    [
        ("select", PreviewError, "project_unavailable"),
        ("load_policy", PreviewError, "unavailable_policy"),
        ("identify", AdmissionError, "unavailable_input"),
    ],
)
def test_provider_failure_is_redacted(context, provider, expected_type, code, error_type):
    _, current, _ = context

    def unavailable(*args):
        raise error_type("synthetic private provider detail")

    providers = {
        "select": lambda: current["selection"],
        "load_policy": lambda selection: current["policy"],
        "identify": lambda selection, source_id: capture(selection.root, source_id).sha256,
    }
    providers[provider] = unavailable
    with pytest.raises(expected_type, match=f"^{code}$") as error:
        ExperimentPreview(**providers).preview()
    assert "synthetic private provider detail" not in "".join(format_exception(error.value))


def test_process_control_exceptions_still_propagate(context):
    service, _, _ = context

    def interrupted(fingerprint):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        service.validate_execution(service.preview(), interrupted)


def test_standalone_preview_example_prints_a_redacted_plan(tmp_path):
    script = Path(__file__).resolve().parents[2] / "examples" / "preview.py"
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    plan = json.loads(result.stdout)
    assert plan["action"] == "synthetic-measurement-v1"
    assert plan["expected_inputs"] == ["synthetic-motion"]
    assert plan["policy"] == "synthetic-measurement"
    assert plan["cancellation"] == "discard-preview"
    assert len(plan["fingerprint"]) == 64
    assert "/" not in result.stdout
    assert "synthetic-participant" not in result.stdout
    assert not list(tmp_path.iterdir())


def test_run_sample_reopens_the_temporary_result(tmp_path):
    script = Path(__file__).resolve().parents[2] / "examples" / "preview.py"
    result = subprocess.run(
        [sys.executable, str(script), "--run-sample"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == {"bytes": 17, "status": "verified"}
    assert not list(tmp_path.iterdir())


def test_retry_sample_returns_one_verified_run(tmp_path):
    script = Path(__file__).resolve().parents[2] / "examples" / "preview.py"
    result = subprocess.run(
        [sys.executable, str(script), "--retry-sample"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"status": "verified", "same_run": True, "bytes": 17}
    assert not list(tmp_path.iterdir())
