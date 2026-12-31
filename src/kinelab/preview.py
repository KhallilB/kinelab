"""Preview and revalidate a fixed synthetic measurement without starting a job."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from hashlib import sha256

from .admission import Admission, Inventory, Policy
from .projects import Selection


class PreviewError(ValueError):
    """The operator's preview cannot be used for execution."""


@dataclass(frozen=True)
class Plan:
    fingerprint: str
    action: str
    expected_inputs: tuple[str, ...]
    policy: str
    policy_fingerprint: str
    workload: str
    output_class: str
    cancellation: str


@dataclass(frozen=True)
class ValidatedExperiment:
    plan: Plan
    selection: Selection = field(repr=False)
    admission: Admission = field(repr=False)
    inventory: Inventory = field(repr=False)


def _fingerprint(payload: object) -> str:
    data = json.dumps(payload, default=sorted, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def _call_provider[T, **P](
    code: str, provider: Callable[P, T], *args: P.args, **kwargs: P.kwargs
) -> T:
    """Keep provider exception details at the host boundary."""
    try:
        return provider(*args, **kwargs)
    except Exception:  # noqa: BLE001
        raise PreviewError(code) from None


def _require_approval(fingerprint: str, lookup: Callable[[str], bool] | None) -> None:
    if not callable(lookup):
        raise PreviewError("approval_required")
    approved = _call_provider("approval_unavailable", lookup, fingerprint)
    if approved is not True:
        raise PreviewError("approval_required")


class ExperimentPreview:
    """Use trusted, read-only providers scoped to the host's approved project."""

    def __init__(
        self,
        select: Callable[[], Selection] | None = None,
        load_policy: Callable[[Selection], Policy] | None = None,
        identify: Callable[[Selection, str], str] | None = None,
    ):
        if not callable(select):
            raise PreviewError("project_unavailable")
        if not callable(load_policy):
            raise PreviewError("unavailable_policy")
        if not callable(identify):
            raise PreviewError("unavailable_input")
        self._select = select
        self._load_policy = load_policy
        self._identify = identify

    def preview(self) -> Plan:
        return self._current().plan

    def validate_execution(
        self, plan: Plan, is_approved: Callable[[str], bool] | None = None
    ) -> ValidatedExperiment:
        """Re-admit the selected inputs and confirm the host approved this plan."""
        _require_approval(plan.fingerprint, is_approved)
        current = self._current()
        if current.plan != plan:
            raise PreviewError("stale_plan")
        _require_approval(current.plan.fingerprint, is_approved)
        return current

    def _current(self) -> ValidatedExperiment:
        selection = self._selection()
        policy = self._policy(selection)

        def checked_policy() -> Policy:
            if self._selection() != selection:
                raise PreviewError("stale_selection")
            current = self._policy(selection)
            if current != policy:
                raise PreviewError("stale_policy")
            return current

        admission = Admission(
            checked_policy,
            lambda name: _call_provider("unavailable_input", self._identify, selection, name),
        )
        inventory = admission.approve(("synthetic-motion",), "synthetic-measurement", "test")
        description = {
            "action": "synthetic-measurement-v1",
            "expected_inputs": inventory.required,
            "policy": inventory.purpose,
            "policy_fingerprint": _fingerprint(asdict(policy)),
            "workload": "small-cpu",
            "output_class": "measurement",
            "cancellation": "discard-preview",
        }
        fingerprint = _fingerprint(
            {
                "plan": description,
                "project": selection.project,
                "root": str(selection.root),
                "capability": selection.capability,
                "policy_version": selection.policy_version,
                "split": inventory.split,
            }
        )
        return ValidatedExperiment(
            Plan(fingerprint=fingerprint, **description), selection, admission, inventory
        )

    def _selection(self) -> Selection:
        selection = _call_provider("project_unavailable", self._select)
        if not isinstance(selection, Selection) or selection.capability != "coverage":
            raise PreviewError("project_unavailable")
        return selection

    def _policy(self, selection: Selection) -> Policy:
        policy = _call_provider("unavailable_policy", self._load_policy, selection)
        if not isinstance(policy, Policy):
            raise PreviewError("unavailable_policy")
        return policy
