"""Read one reviewer-approved character draft within a single investigation."""

import json
from collections.abc import Callable
from copy import deepcopy
from secrets import token_hex

from .answer import AnswerInvestigation
from .character_studio import CharacterProject, inspect_draft
from .comparisons.context import ReviewConnection
from .review_queue import permitted


def _canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


class CharacterReview:
    """Create once per session. Advance the host grant revision on any input change."""

    def __init__(
        self,
        connection: ReviewConnection,
        pending: AnswerInvestigation,
        turn: str,
        citation: dict,
        project: CharacterProject,
        approved: bytes,
        load: Callable[[], bytes],
    ):
        self._connection = connection
        self._pending = pending
        self._turn = turn
        self._citation = deepcopy(citation)
        self._project = project
        self._approved = approved
        self._load = load
        self._source = pending.inspection
        self._short = pending.incomplete
        self._provider = pending.grant_revision
        self._revision = pending.revision()
        self._ref = token_hex(24)

    def _bound(self):
        pending = self._pending
        return (
            pending.grant_revision is self._provider
            and pending.inspection is self._source
            and pending.incomplete is self._short
            and self._connection.same_turn(self._turn)
        )

    def _current(self):
        return (
            self._revision is not None
            and self._citation.get("status") == "ready"
            and self._bound()
            and permitted(self._connection, self._source.incidents)
            and permitted(self._connection, self._short.incidents)
            and self._pending.revision() == self._revision
            and self._bound()
            and self._source.digest == self._project.pack.digest()
        )

    def available(self, connection, pending):
        return self.read(connection, pending, turn_ref=self._turn)["status"] == "ready"

    def _authorized(self, connection, pending):
        try:
            return (
                connection is self._connection
                and pending is self._pending
                and type(self._approved) is bytes
                and 0 < len(self._approved) <= 8192
                and self._current()
                and self._load() == self._approved
                and self._current()
            )
        except Exception:  # noqa: BLE001 - Host errors can contain local paths.
            return False

    def _inspect(self, connection, pending, turn_ref):
        if turn_ref != self._turn or not self._authorized(connection, pending):
            raise ValueError
        result = inspect_draft(
            connection,
            pending,
            self._turn,
            self._citation,
            self._project,
            saved=self._approved.decode(),
            include_samples=True,
        )
        if not self._authorized(connection, pending):
            raise ValueError
        return result

    def _report(self, result, sample):
        draft = result["draft"]
        motion = result["motion"]
        joints = motion["joints"]
        frames = result["frames"]
        if len(joints) > 64 or len(draft["settings"]) > 32:
            raise ValueError
        report = {
            "status": "ready",
            "turn_ref": self._turn,
            "draft_ref": self._ref,
            "source": draft["window"],
            "cited_seconds": draft["cited_seconds"],
            "selection": result["selection"],
            "subject": draft["subject"],
            "profile_revision": draft["profile_revision"],
            "evaluation_revision": draft["evaluation_revision"],
            "settings": draft["settings"],
            "unit": motion["unit"],
            "limitation": (
                "Synthetic joint centers illustrate the rig. Only body and ball positions "
                "were recorded. Contact and perceived quality remain untested."
            ),
        }
        numbers = [f["sample"] for f in frames]
        if sample is None:
            joint = max(joints, key=lambda j: j["max_gap"])
            index = max(range(len(frames)), key=lambda i: joint["samples"][i]["gap"])
            report.update(
                samples=numbers,
                largest_gap={
                    "joint": joint["name"],
                    "gap": joint["max_gap"],
                    "sample": numbers[index],
                },
            )
        else:
            index = numbers.index(sample)
            frame = frames[index]
            report.update(
                sample=sample,
                seconds=frame["seconds"],
                previous_sample=numbers[index - 1] if index else None,
                held=frame["held"],
                reason=frame["reason"],
                joints=[
                    {
                        "name": j["name"],
                        **{
                            key: j["samples"][index][key]
                            for key in ("gap", "reference_travel", "draft_travel")
                        },
                    }
                    for j in joints
                ],
            )
        if len(_canonical(report)) > 16384:
            raise ValueError
        return report

    def read(self, connection, pending, **args):
        detail = args.keys() == {"turn_ref", "draft_ref", "sample"}
        if type(args.get("turn_ref")) is not str or (not detail and len(args) != 1):
            return {"status": "invalid_request"}
        if detail and (type(args["sample"]) is not int or type(args["draft_ref"]) is not str):
            return {"status": "invalid_request"}
        try:
            if detail and args["draft_ref"] != self._ref:
                raise ValueError
            return self._report(
                self._inspect(connection, pending, args["turn_ref"]), args.get("sample")
            )
        except Exception:  # noqa: BLE001 - Do not expose host failures to the client.
            return {
                "status": "unavailable",
                "next_step": "Ask the reviewer to check the current draft and citation.",
            }

    def reopen(self, detail: dict) -> str:
        """Only the local reviewer may reopen a verified detail in the static reader."""
        try:
            if detail["draft_ref"] != self._ref or type(detail["sample"]) is not int:
                raise ValueError
            result = self._inspect(self._connection, self._pending, detail["turn_ref"])
            expected = self._report(result, detail["sample"])
            if _canonical(expected) != _canonical(detail):
                raise ValueError
            draft = next(
                row["draft"]
                for row in result["samples"]
                if row["selection"]["sample"] == detail["sample"]
            )
            # The static reader matches the project's field order and JSON spacing exactly.
            controls = self._project.plan.intervals[0].profile.controls
            draft["settings"] = {c.source: draft["settings"][c.source] for c in controls}
            return json.dumps(draft)
        except Exception:  # noqa: BLE001 - Do not return host details.
            raise ValueError("draft_unavailable") from None
