"""Reconcile a host job with its verified sample receipt."""

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal

from .execution import (
    ExecutionError,
    WriterBusy,
    _check_paths,
    _input_digest,
    _plan_bytes,
    execute_sample,
)
from .preview import (
    ExperimentPreview,
    Plan,
    ValidatedExperiment,
    _call_provider,
    _require_approval,
)
from .publication import (
    PublicationError,
    _project_directory,
    _publish,
    _receipt_path,
    open_receipt,
)
from .receipt import ReceiptError, resolve_receipt
from .snapshot import SnapshotError

HostState = Literal["ready", "running", "cancelled", "failed", "completed", "unknown"]


@dataclass(frozen=True)
class Recovery:
    state: Literal["verified", "pending", "interrupted", "unconfirmed"]
    run_id: str | None = None


def _claim(
    reference: Path, run_id: str, state: HostState, root: Path
) -> Literal["new", "existing", "unknown"]:
    payload = run_id.encode()
    try:
        if not S_ISDIR(reference.parent.lstat().st_mode):
            return "unknown"
        if S_ISREG(reference.lstat().st_mode) and reference.read_bytes() == payload:
            return "existing"
    except FileNotFoundError:
        if state == "ready":
            # A lost claim does not make an existing run safe to repeat.
            for path in (root / run_id, _receipt_path(reference.parent, run_id)):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                except OSError:
                    return "unknown"
                return "unknown"
            try:
                _publish(reference, payload, conflict="request_exists")
                return "new"
            except PublicationError as error:
                if str(error) != "request_exists":
                    raise
    except OSError:
        return "unknown"
    return "unknown"


def _check_host(state: HostState, marker: Path) -> Recovery | None:
    if state in ("cancelled", "failed"):
        try:
            _publish(marker, b"interrupted", conflict="already_interrupted")
        except PublicationError as error:
            if str(error) != "already_interrupted":
                raise
        return Recovery("interrupted")
    try:
        marker.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return Recovery("unconfirmed")
    else:
        return Recovery("interrupted")
    if state == "running":
        return Recovery("pending")
    if state not in ("ready", "completed"):
        return Recovery("unconfirmed")
    return None


def _request_files(
    store: Path, project: str, job_id: str, plan: Plan
) -> tuple[Path, Path, str]:
    directory = _project_directory(store, project)
    key = sha256(job_id.encode()).hexdigest()
    reference = directory / f"request-v1-{key}"
    identity = sha256(f"{plan.fingerprint}:{key}".encode()).hexdigest()
    run_id = f"run-{identity}"
    marker = directory / f"interrupted-v1-{key}"
    return reference, marker, run_id


def _verified_receipt(current: ValidatedExperiment, store: Path, run_id: str) -> bool:
    selection = current.selection
    project = selection.project
    try:
        receipt = open_receipt(store, run_id, approved_project=project)
        resolve_receipt(receipt, selection.root, approved_project=project)
    except (PublicationError, ReceiptError, SnapshotError):
        return False
    return receipt.policy.sha256 == sha256(
        _plan_bytes(current.plan)
    ).hexdigest() and receipt.dataset.sha256 == _input_digest(current)


def recover_sample(
    service: ExperimentPreview,
    plan: Plan,
    *,
    store: Path,
    job_id: str,
    is_approved: Callable[[str], bool],
    host_state: Callable[[], HostState],
    cpu_slot: AbstractContextManager[None] | None = None,
) -> Recovery:
    """Only a fresh request from a ready host may launch a producer."""
    if type(job_id) is not str or not job_id.strip():
        raise ValueError("invalid_job_id")
    _require_approval(plan.fingerprint, is_approved)
    selection = service._selection()
    try:
        _check_paths(selection.root)
    except OSError:
        raise ExecutionError("invalid_input") from None
    current = service.validate_execution(plan, is_approved)
    if current.selection != selection:
        raise PublicationError("stale_selection")
    project = selection.project
    reference, marker, run_id = _request_files(store, project, job_id, plan)
    state = _call_provider("state_unavailable", host_state)
    if stopped := _check_host(state, marker):
        return stopped
    claim = _claim(reference, run_id, state, selection.root)
    if claim == "unknown":
        return Recovery("unconfirmed")
    if claim == "new":
        with cpu_slot if cpu_slot is not None else nullcontext():
            state = _call_provider("state_unavailable", host_state)
            if stopped := _check_host(state, marker):
                return stopped
            if state != "ready":
                return Recovery("unconfirmed")
            try:
                execute_sample(
                    service, plan, store=store, is_approved=is_approved, reserved_run_id=run_id
                )
            except PublicationError:
                _check_host(_call_provider("state_unavailable", host_state), marker)
                raise
            except WriterBusy:
                try:
                    reference.unlink()
                except OSError:
                    raise PublicationError("store_unavailable") from None
                raise

    verified = _verified_receipt(current, store, run_id)
    if stopped := _check_host(_call_provider("state_unavailable", host_state), marker):
        return stopped
    if not verified:
        return Recovery("unconfirmed")
    return Recovery("verified", run_id)
