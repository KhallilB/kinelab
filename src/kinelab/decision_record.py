"""Read-only history for a host-approved decision on one comparison."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from typing import Literal

from pydantic import BaseModel, NonNegativeInt

from .authority import AuthorityResult
from .citations import Check, ReplayLinks
from .comparisons.context import ReviewConnection
from .decision_view import DecisionRow
from .workspace import Key


class Report(BaseModel, frozen=True, strict=True, extra="forbid"):
    revision: Key
    specified_outcomes: NonNegativeInt
    inferred_disagreements: NonNegativeInt


@dataclass(frozen=True)
class ReviewFacts:
    """Host checks and field grant for the selected comparison only."""

    reference: str
    checks: tuple[str, ...]
    scorecard_receipt: str
    scorecard: Check
    replay: Check
    events: AuthorityResult
    report: Report
    study: Literal["pending", "reviewed"]


def _require(condition):
    if not condition:
        raise ValueError("decision_unavailable")


def _digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _encoded(note: dict) -> bytes:
    return json.dumps(note, sort_keys=True, allow_nan=False).encode()


def _chosen(note: dict, choice: str) -> bytes:
    _require(choice in ("keep", "reject", "inconclusive"))
    _require(choice != "keep" or not note["open_questions"])
    return _encoded(note | {"choice": choice})


def _create(path: Path, data: bytes):
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        _require(path.read_bytes() == data)


@dataclass(frozen=True)
class DecisionHistory:
    """Use a stable host-owned directory. A missing grant denies the whole note."""

    root: Path
    authorize: Callable[[], ReviewFacts | None]

    def draft(self, connection: ReviewConnection, *, reason: str) -> dict:
        facts = self.authorize()
        review = connection.get_review()
        _require(facts and review["status"] == "ready" and review["completeness"] == "complete")
        _require(facts.checks and facts.report.revision != review["evidence_revision"])
        _require(
            reason
            in (
                "Required event changed.",
                "Review is incomplete.",
                "Evidence supports this version.",
            )
        )
        rows = []
        for check in facts.checks:
            item = connection.inspect_check(turn_ref=review["turn_ref"], check_id=check)
            _require(item["status"] == "ready" and "row" in item)
            rows.append(item["row"])
        if facts.events.interval_id is not None:
            _require(any(row["window_id"] == facts.events.interval_id for row in rows))
        evidence = connection._coverage()
        _require(
            evidence.receipts
            and evidence.receipt_digests
            and evidence.summary.status == "matched"
        )
        _require(facts.reference == _digest("".join(evidence.receipt_digests).encode()))
        _require(re.fullmatch("[0-9a-f]{64}", facts.scorecard_receipt))
        _require(facts.scorecard == Check("verified", "claims_verified"))
        _require(
            facts.replay
            in (
                Check("verified", "replay_verified"),
                Check("blocked", "replay_mismatch", links=tuple(ReplayLinks.model_fields)),
            )
        )
        _require(self.authorize() == facts)
        _require(connection.get_review() == review and connection._coverage() == evidence)
        baseline = evidence.receipts[0]
        questions = []
        if facts.events.status not in ("verified", "inapplicable"):
            questions.append("Check the required events against the original trace.")
        if facts.study != "reviewed":
            questions.append("Complete the human study.")
        if facts.replay.status != "verified":
            questions.append("Link the reported replay to the measured run.")
        if reason == "Evidence supports this version.":
            _require(not questions)
        if reason == "Required event changed.":
            _require(facts.events.status == "event_mismatch")
        return {
            "schema": "decision-record-v1",
            "status": "ready",
            **{
                key: review[key]
                for key in ("project", "selection", "sample", "unit", "evidence_revision")
            },
            "comparison": facts.reference,
            "plan": baseline.plan.sha256,
            "baseline": evidence.receipt_digests[0],
            "candidate": evidence.receipt_digests[1],
            "measurements": rows,
            "limitation": item["limitation"],
            "scorecard": facts.scorecard.status,
            "scorecard_receipt": facts.scorecard_receipt,
            "events": facts.events.status,
            "study": facts.study,
            "counterexample": facts.events.interval_id
            or next((r["window_id"] for r in rows if r["change"] == "worsened"), None),
            "reported": {
                **facts.report.model_dump(),
                "link": "linked" if facts.replay.status == "verified" else "unlinked",
            },
            "open_questions": questions,
            "next_step": questions[0] if questions else "Ask a reviewer to check the decision.",
            "choice": None,
            "reason": reason,
            "approved": False,
            "published": False,
        }

    def save(self, connection: ReviewConnection, draft: dict, *, choice: str) -> str:
        _require(_encoded(draft) == _encoded(self.draft(connection, reason=draft["reason"])))
        data = _chosen(draft, choice)
        reference = _digest(data)
        _create(self.root / f"{reference}.json", data)
        return reference

    def _current(self, connection, reference):
        _require(re.fullmatch("[0-9a-f]{64}", reference))
        data = (self.root / f"{reference}.json").read_bytes()
        _require(_digest(data) == reference)
        saved = json.loads(data)
        note = self.draft(connection, reason=saved["reason"])
        _require(data == _chosen(note, saved["choice"]))
        return saved

    def share(self, connection: ReviewConnection, reference: str):
        self._current(connection, reference)
        _create(self.root / f"{reference}.shared", reference.encode())


@dataclass(frozen=True)
class SharedDecision:
    history: DecisionHistory
    reference: str
    _approval: tuple[int, int, int] | None = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "_approval", self._version())

    def _version(self):
        if not isinstance(self.reference, str) or not re.fullmatch(
            "[0-9a-f]{64}", self.reference
        ):
            return None
        grant = self.history.root / f"{self.reference}.shared"
        try:
            if self.history.root.is_symlink():
                return None
            stat = grant.lstat()
            if not S_ISREG(stat.st_mode) or stat.st_size != 64:
                return None
        except OSError:
            return None
        return stat.st_dev, stat.st_ino, stat.st_ctime_ns

    def import_history(self, connection: ReviewConnection, folder: Path):
        note = self.read(connection)
        _require(note["status"] == "ready")
        _create(folder / f"{self.reference}.history.json", _encoded(note))

    def read(self, connection: ReviewConnection) -> dict:
        try:
            _require(self._approval is not None and self._version() == self._approval)
            grant = self.history.root / f"{self.reference}.shared"
            _require(grant.read_bytes() == self.reference.encode())
            _require(self._version() == self._approval)
            note = self.history._current(connection, self.reference)
            _require(self._version() == self._approval)
            return note
        except Exception:  # noqa: BLE001 - Host grant failures can include private details.
            return {
                "status": "unavailable",
                "code": "decision_unavailable",
                "next_step": "Check sharing and reopen the approved review.",
            }


def text(note: dict) -> str:
    report = note["reported"]
    lines = [
        f"{note['choice'] or 'Draft'} · {note['reason']}",
        f"{note['project']} · {note['selection']} · {note['unit']} {note['sample']} · {note['evidence_revision']}",
        *(
            f"{key.title()} {note[key]}"
            for key in ("comparison", "plan", "baseline", "candidate")
        ),
        f"Scorecard receipt {note['scorecard_receipt']}",
        f"Measured · Scorecard {note['scorecard']} · Events {note['events']} · Study {note['study']}",
    ]
    for item in note["measurements"]:
        row = DecisionRow(label=item["metric_id"], **item)
        lines.append(
            f"{row.metric_id} · {row.window_id} · baseline {row.display(row.baseline)} · candidate {row.display(row.candidate)} · difference {row.difference()} · {row.preferred} preferred · {row.change}"
        )
    lines.extend(
        [
            note["limitation"],
            f"Counterexample · {note['counterexample'] or 'None recorded'}",
            f"Reported replay · {report['revision']} · {report['link']} · {report['specified_outcomes']} specified outcomes · {report['inferred_disagreements']} inferred disagreements",
            *("Open · " + question for question in note["open_questions"]),
            f"Next human check · {note['next_step']}",
            "No approval or publication.",
        ]
    )
    return "\n".join(lines)
