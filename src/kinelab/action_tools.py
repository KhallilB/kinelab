"""Submit one host-selected synthetic measurement after independent approval."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256

from .comparisons.context import ReviewConnection
from .job_status import JobReview, can_read_job, job_status
from .preview import _call_provider, _fingerprint
from .recovery import _request_files, recover_sample
from .snapshot import capture


@dataclass(frozen=True)
class ApprovedAction:
    job: JobReview
    caller: str
    current_caller: Callable[[], str | None]
    granted: Callable[[str], bool]


def _refusal():
    return {
        "status": "unavailable",
        "code": "action_unavailable",
        "next_step": "Check the original request status with the host. Verify access, inputs and approval before retrying.",
    }


class ActionSession:
    def __init__(self, connection: ReviewConnection, action: ApprovedAction):
        self.connection = connection
        self.action = action
        source = action.job
        self.launch = sha256(source.launch).hexdigest()
        key = _fingerprint([source.job_id, action.caller, self.launch, str(source.store)])
        self.job = replace(source, job_id=key)
        self.previewed = False

    def _caller_matches(self) -> bool:
        return (
            _call_provider("caller_unavailable", self.action.current_caller)
            == self.action.caller
        )

    def _has_access(self) -> bool:
        return can_read_job(self.connection, self.job) and self._caller_matches()

    def available(self) -> bool:
        connection = self.connection
        action = self.action
        try:
            return (
                bool(action.caller.strip() and action.job.job_id.strip())
                and self.job.store.is_absolute()
                and self._caller_matches()
                and can_read_job(connection, self.job)
                and capture(connection._path.parent, connection._path.name).sha256
                == self.launch
                and self.job.service.preview() == self.job.plan
                and self._has_access()
            )
        except (OSError, ValueError):
            return False

    def _reference(self, turn_ref):
        if not self.available():
            return None
        review = self.connection.get_review()
        if review.get("status") != "ready" or review["turn_ref"] != turn_ref:
            return None
        job = self.job
        _, _, run = _request_files(job.store, review["project"], job.job_id, job.plan)
        return run.removeprefix("run-")

    def preview(self, turn_ref: str) -> dict:
        ref = self._reference(turn_ref)
        if not ref:
            return _refusal()
        self.previewed = True
        plan = self.job.plan
        return {
            "schema": "action-preview-v1",
            "status": "ready",
            "request_ref": ref,
            "action": plan.action,
            "inputs": list(plan.expected_inputs),
            "effect": "Count bytes in the synthetic input once. Save the run and receipt locally.",
            "workload": plan.workload,
            "producer_timeout_seconds": 10,
            "output": plan.output_class,
            "cancellation": "Withhold or revoke approval before launch. A running count may finish.",
            "next_step": "Ask the operator to approve this exact request outside chat. A message is not approval.",
        }

    def status(self, turn_ref: str, request_ref: str) -> dict:
        if not request_ref or self._reference(turn_ref) != request_ref:
            return _refusal()
        result = job_status(self.connection, self.job)
        if result.get("request_ref") != request_ref or not self.available():
            return _refusal()
        if result["state"] == "queued":
            return result | {
                "state": "unsent",
                "last_confirmed": "no_submission",
                "cancel_by": None,
                "action": "review_approval",
                "next_step": "No request was submitted. Check operator approval before submitting the preview.",
            }
        return result

    def submit(self, turn_ref: str, request_ref: str) -> dict:
        job = self.job

        def approved(key):
            return (
                key == job.plan.fingerprint
                and self._reference(turn_ref) == request_ref
                and self.action.granted(request_ref) is True
                and self._has_access()
            )

        if not self.previewed or not request_ref:
            return _refusal()
        try:
            recover_sample(
                job.service,
                job.plan,
                store=job.store,
                job_id=job.job_id,
                is_approved=approved,
                host_state=job.host_state,
            )
        except (ValueError, RuntimeError, OSError):
            return _refusal()
        return self.status(turn_ref, request_ref)
