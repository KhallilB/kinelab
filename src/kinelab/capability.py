"""Extract standard training windows from one approved local export."""

import json
from collections.abc import Callable

from pydantic import TypeAdapter

from . import isolation
from .admission import Admission, AdmissionError, Inventory
from .pairing import Identifier
from .pool import Window
from .receipt import _reject_duplicate_fields

_ID = TypeAdapter(Identifier)


def available_providers() -> tuple[tuple[str, str], ...]:
    """List supported adapters without checking the host or running a command."""
    return (("cut", "v1"),)


def preview_provider(provider: str, version: str) -> tuple[str, ...]:
    if (
        type(provider) is not str
        or type(version) is not str
        or (provider, version) not in available_providers()
    ):
        raise ValueError("unknown_provider")
    return isolation._CUT


def export_windows(
    admission: Admission,
    inventory: Inventory,
    reader: Callable[[str], bytes],
    *,
    provider: str,
    version: str,
) -> dict[str, Window]:
    """Read LF-terminated rows of interval ID, tab and one Window JSON object."""
    preview_provider(provider, version)
    if (
        inventory.purpose != "train"
        or inventory.split != "train"
        or len(inventory.required) != 1
    ):
        raise AdmissionError("restricted_purpose")
    isolation._require_runtime()
    (data,) = admission.use(inventory, reader)
    (name,) = inventory.required
    source = next(item for item in inventory.sources if item.id == name)
    output = isolation._run(data, extract=True)
    try:
        if not data.endswith(b"\n") or not output.endswith(b"\n"):
            raise ValueError
        windows = {}
        for row, payload in zip(data[:-1].split(b"\n"), output[:-1].split(b"\n"), strict=True):
            key, expected = row.split(b"\t")
            interval = _ID.validate_python(key.decode("ascii"))
            if interval in windows or payload != expected:
                raise ValueError
            json.loads(payload, object_pairs_hook=_reject_duplicate_fields)
            window = Window.model_validate_json(payload)
            if window.source != name or set(window.plan.actors) != source.participants:
                raise ValueError
            if any(
                item.actor not in source.participants
                for item in (*window.visibility, *window.readings)
            ):
                raise ValueError
            windows[interval] = window
        return windows
    except (ValueError, RecursionError):
        raise ValueError("invalid_export") from None
