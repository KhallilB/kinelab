"""Inspect one approved sample request without claiming or resuming it."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from .comparisons.context import ReviewConnection
from .preview import (
    ExperimentPreview,
    Plan,
    ValidatedExperiment,
    _call_provider,
    _require_approval,
)
from .publication import _receipt_path
from .recovery import HostState, _request_files, _verified_receipt


@dataclass(frozen=True)
class JobReview:
    """Only the host binds a job and its live approval to an exact launch."""

    launch: bytes
    service: ExperimentPreview
    plan: Plan
    store: Path
    job_id: str
    is_approved: Callable[[str], bool]
    host_state: Callable[[], HostState]


def can_read_job(connection: ReviewConnection, job: JobReview | None) -> bool:
    if connection._resume is not None:
        return False
    scope = connection._initial
    if not job or not scope or scope.launch_sha256 != sha256(job.launch).hexdigest():
        return False
    try:
        _require_approval(job.plan.fingerprint, job.is_approved)
        return (
            bool(job.job_id.strip())
            and scope.binding == job.service._selection()
            and connection.get_review()["status"] == "ready"
        )
    except ValueError:
        return False


_GUIDANCE = {
    "queued": ("request_queued", "wait", "Wait for the host to start this request."),
    "active": ("started", "wait", "Wait for the host to finish this request."),
    "interrupted": (
        "interrupted",
        "check_host",
        "Check the interruption with the host before resuming.",
    ),
    "unknown_effect": (
        "unconfirmed",
        "reconcile",
        "Ask the host to reconcile this request before submitting any work.",
    ),
    "complete": (
        "receipt_verified",
        "review",
        "The result was saved. Review the verified receipt.",
    ),
    "rejected": (
        "unconfirmed",
        "inspect_evidence",
        "Ask the host to verify the original request and saved evidence.",
    ),
}


def _exists(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _state(
    job: JobReview, current: ValidatedExperiment, reference: Path, marker: Path, run_id: str
) -> str:
    def host():
        return _call_provider("state_unavailable", job.host_state)

    try:
        state = host()
        if _exists(reference.parent) and not S_ISDIR(reference.parent.lstat().st_mode):
            return "rejected"
        claimed = _exists(reference)
        if claimed and (
            not S_ISREG(reference.lstat().st_mode) or reference.read_bytes() != run_id.encode()
        ):
            return "rejected"
        if state in ("cancelled", "failed") or _exists(marker):
            return "interrupted"
        if state == "running":
            return "active"
        if state not in ("ready", "completed"):
            return "unknown_effect"
        receipt = _receipt_path(reference.parent, run_id)
        if not claimed:
            if _exists(receipt) or _exists(current.selection.root / run_id):
                return "unknown_effect"
            return "queued" if state == "ready" else "unknown_effect"
        if not _exists(receipt):
            return "unknown_effect"
        verified = _verified_receipt(current, job.store, run_id)
        final = host()
        if final in ("cancelled", "failed") or _exists(marker):
            return "interrupted"
        if final not in ("ready", "completed"):
            return "unknown_effect"
        return "complete" if verified else "rejected"
    except (OSError, ValueError):
        return "unknown_effect"


def job_status(connection: ReviewConnection, job: JobReview) -> dict:
    unavailable = {"status": "unavailable", "next_step": "Check job access with the host."}
    if not can_read_job(connection, job):
        return unavailable
    try:
        current = job.service.validate_execution(job.plan, job.is_approved)
        if current.selection != connection._initial.binding:
            return unavailable
        reference, marker, run_id = _request_files(
            job.store, current.selection.project, job.job_id, job.plan
        )
        state = _state(job, current, reference, marker, run_id)
        final = job.service.validate_execution(job.plan, job.is_approved)
        if final.selection != current.selection:
            return unavailable
    except (OSError, ValueError):
        return unavailable
    if not can_read_job(connection, job):
        return unavailable
    step, action, next_step = _GUIDANCE[state]
    return {
        "schema": "job-status-v1",
        "status": "ready",
        "request_ref": run_id.removeprefix("run-"),
        "state": state,
        "last_confirmed": step,
        "receipt": run_id if state == "complete" else None,
        "action": action,
        "next_step": next_step,
        "cancel_by": "host" if state in ("queued", "active") else None,
    }
