"""Preview one host-selected replacement against a reopened comparison."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .admission import Admission, AdmissionError, Policy
from .compare_preview import ComparisonPreview, ExportChoice, preview_comparison
from .comparisons.reopen import _Comparison


def _host(provider, *args):
    try:
        return provider(*args)
    except Exception:  # noqa: BLE001 - Provider diagnostics can contain private paths.
        raise AdmissionError("unavailable_input") from None


def _details(export):
    choice = export.choice
    return {
        "source": choice.source_id,
        "source_sha256": choice.source_sha256,
        "dataset_sha256": choice.dataset_sha256,
        "evaluator_sha256": choice.evaluator_sha256,
        "mapping_id": choice.mapping_id,
        "mapping_sha256": export.mapping_sha256,
        "schema_sha256": export.schema_sha256,
        "mapping": export.profile.model_dump(mode="json", by_alias=True),
        "seconds": [str(value) for value in export.seconds],
        "rows": export.rows,
    }


def _encoded(result):
    return json.dumps(result, sort_keys=True).encode()


@dataclass(frozen=True)
class Repeat:
    connection: _Comparison
    reference: str
    original: ComparisonPreview
    candidate: ExportChoice
    policy: Policy
    authorize: Callable[[], Policy | None]
    read: Callable[[str], bytes]

    def preview(self, connection, *, turn_ref):
        denied = {
            "status": "unavailable",
            "next_step": "Reopen the saved comparison and check approval for both exports and mappings.",
        }
        if connection is not self.connection or self.reference != connection.reference:
            return denied
        review = connection.get_review()
        if review["status"] != "ready" or turn_ref != review["turn_ref"]:
            return denied
        original = self.original.choices
        if (
            self.original.status != "matched"
            or review["project"] != original.project
            or connection._initial.binding.policy_version != self.policy.revision
            or self.candidate.source_id == original.candidate.source_id
            or not connection.can_inspect()
        ):
            return denied
        evidence = connection._coverage()
        if evidence.summary.status != "matched" or evidence.plan != original.plan:
            return denied
        for choice, receipt in zip(
            (original.baseline, original.candidate), evidence.receipts, strict=True
        ):
            if receipt.run_id != choice.source_id or not any(
                item.id == "export" and item.sha256 == choice.source_sha256
                for item in receipt.outputs
            ):
                return denied

        def current():
            policy = _host(self.authorize)
            return policy if policy == self.policy else None

        def read(name):
            return _host(self.read, name)

        gate = Admission(current, lambda name: sha256(read(name)).hexdigest())

        def check(request):
            return preview_comparison(
                request,
                approved_project=review["project"],
                approved_plan=original,
                gate=gate,
                read=read,
            )

        if check(original) != self.original:
            return denied
        prior = gate.last_approved
        try:
            result = check(original.model_copy(update={"candidate": self.candidate}))
        except ValueError:
            return denied
        if (
            result.status not in {"matched", "blocked"}
            or result.baseline != self.original.baseline
            or connection.get_review() != review
            or connection._coverage() != evidence
        ):
            return denied
        # The parent reader can invalidate an earlier source grant.
        inventory = gate.last_approved
        if not prior or not inventory:
            return denied
        required = tuple(dict.fromkeys(prior.required + inventory.required))
        try:
            gate.approve(required, inventory.purpose, inventory.split)
        except AdmissionError:
            return denied
        if connection.get_review() != review:
            return denied
        previous = _details(self.original.candidate)
        previous["missing_samples"] = self.original.missing_samples
        candidate = _details(result.candidate)
        candidate["missing_samples"] = result.missing_samples
        changes = [
            key
            for key, value in previous["mapping"].items()
            if value != candidate["mapping"][key]
        ]
        changes.extend(
            key
            for key in (
                "dataset_sha256",
                "evaluator_sha256",
                "mapping_id",
                "mapping_sha256",
                "schema_sha256",
                "seconds",
                "missing_samples",
            )
            if previous[key] != candidate[key]
        )
        return {
            "schema": "repeat-comparison-v1",
            "status": "ready",
            "parent": self.reference,
            "project": review["project"],
            "selection": review["selection"],
            "revision": review["evidence_revision"],
            "plan": evidence.receipts[0].plan.sha256,
            "policy": self.policy.revision,
            "baseline": _details(result.baseline),
            "previous": previous,
            "candidate": candidate,
            "changes": changes,
            "comparison": result.status,
            "code": result.code,
            "matched_samples": result.matched_samples,
            "missing_samples": result.missing_samples,
            "excluded_samples": result.excluded_samples,
            "next_step": result.next_step,
        }

    def save(self, folder: Path, confirm: Callable[[dict], bool]) -> Path | None:
        turn = self.connection.get_review().get("turn_ref")
        result = self.preview(self.connection, turn_ref=turn)
        if result.get("comparison") != "matched":
            return None
        data = _encoded(result)
        if confirm(result) is not True or data != _encoded(
            self.preview(self.connection, turn_ref=turn)
        ):
            return None
        path = folder / f"{sha256(data).hexdigest()}.json"
        with path.open("xb") as output:
            output.write(data)
        return path
