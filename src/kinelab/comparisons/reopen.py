"""Reopen an approved comparison with the original pair of receipt digests."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from ..comparisons.context import ReviewConnection
from ..summary import _refusal


class _Comparison(ReviewConnection):
    def __init__(self, launch: Path, reference: str | None):
        self.reference = reference
        self.refusal = None
        super().__init__(launch)

    def _pin_coverage(self):
        scope = self._initial
        if not scope or scope.selection not in scope.reviews:
            self._initial = None
            return None
        key = scope.selection
        question = scope.reviews[key]

        def identity(item):
            binding = scope.binding
            fields = [
                binding.project,
                str(binding.root),
                binding.policy_version,
                key,
                question.label,
                question.capability,
                item.model_dump(),
            ]
            return sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()

        if self.reference is not None:
            evidence = next(
                (e for e in question.evidence if identity(e) == self.reference[:64]), None
            )
        else:
            evidence = self._pinned[key]
        if not evidence:
            self._initial = None
            return None
        self._pinned = {key: evidence}
        self._initial = replace(scope, reviews={key: question})
        read = super()._pin_coverage()
        if not read:
            self._initial = None
            return None

        # Verify before exposing a turn. The pinned reader rechecks each inspection.
        current = read()
        if current.receipt_digests is None:
            self.refusal = current.summary
            return None
        pair = sha256("".join(current.receipt_digests).encode()).hexdigest()
        reference = identity(evidence) + pair
        if self.reference is not None and self.reference != reference:
            self.refusal = _refusal("catalog_changed")
            return None
        self.reference = reference
        return read

    def get_review(self) -> dict:
        review = super().get_review()
        if review["status"] != "ready":
            return _refusal("project_denied").model_dump(exclude_none=True)
        if self.refusal:
            return self.refusal.model_dump(exclude_none=True)
        return review

    def overview(self, **filters) -> dict:
        review = self.get_review()
        if review["status"] != "ready":
            return review
        return super().overview(**filters)

    def result(self) -> dict:
        review = self.get_review()
        if review["status"] != "ready":
            return review
        answer = self.inspect_check(turn_ref=review["turn_ref"], check_id="coverage")
        if answer["status"] != "ready":
            return answer
        del answer["turn_ref"]
        answer["schema"] = "saved-comparison-v1"
        return {
            **answer,
            "reference": self.reference,
            "reopen": f"Use --resume {self.reference} with the approved launch file.",
        }
