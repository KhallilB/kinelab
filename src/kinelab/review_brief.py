"""Host-held approval for one question at the start of a scored interval."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256

from .decision_view import DecisionRow


@dataclass(frozen=True)
class ReviewRequest:
    role: str
    question: str
    check_id: str
    window_id: str
    unit: str
    preferred: str
    launch_sha256: str
    catalog_sha256: str

    @property
    def request_id(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def preview(self, review: dict, policy: str, row: DecisionRow) -> dict:
        source = f"{review['unit']} {review['sample']}"
        blocker = "The measurements cannot establish the cause."
        follow_up = f"Check the original recording at {source} against both exports."
        missing = [side for side in ("baseline", "candidate") if getattr(row, side) is None]
        if missing:
            measurement = f"{' and '.join(missing)} {self.check_id}"
            blocker = f"The {measurement} measurement is missing."
            follow_up = f"Restore the {measurement} measurement before comparing the runs."
        return {
            "schema": "review-brief-v1",
            "request_id": self.request_id,
            "role": self.role,
            "project": review["project"],
            "policy_version": policy,
            "selection": review["selection"],
            "revision": review["evidence_revision"],
            "question": self.question,
            "agent_check": (
                f"Compare baseline and candidate {self.check_id} in {self.window_id} "
                f"({self.unit}, {self.preferred} preferred)."
            ),
            "clock": f"Scoring starts at source {source}. The scored offset there is 0 seconds.",
            "recording_revision": "unknown",
            "blocker": blocker,
            "human_follow_up": follow_up,
            "actions": ["get_review", "inspect_check", "prepare_reply"],
        }


@dataclass(frozen=True)
class Resume:
    request: ReviewRequest
    authorize: Callable[[], tuple[str, ReviewRequest] | None]
    supported: bool = True

    def allowed(self) -> bool:
        try:
            return self.supported and self.authorize() == (self.request.role, self.request)
        except Exception:  # noqa: BLE001 - Host errors can contain private grant details.
            return False

    def refusal(self) -> dict:
        return {
            "status": "unavailable",
            "code": "request_unavailable" if self.supported else "unsupported_review",
            "next_step": (
                "Ask the host to reauthorize the exact request and verify its evidence."
                if self.supported
                else "Use a compatible client with the same approved request."
            ),
        }
