"""Read only local installation metadata and access flags."""

import os
import re
import warnings
from importlib import metadata

from .execution import _COMMAND


def _version(name):
    try:
        value = metadata.version(name)
        if re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:\.dev[0-9]{1,6})?", value):
            return value
    except metadata.PackageNotFoundError:
        return "missing"
    except Exception:  # noqa: BLE001 - Installation errors can contain paths.
        return "unknown"
    return "unknown"


def _accessible(path, mode):
    try:
        return os.access(path, mode)
    except OSError:
        return False


def support_preview() -> dict[str, str]:
    packages = (
        "kinelab",
        "pydantic",
        "mcp",
        "duckdb",
        "rerun-sdk",
        "scipy",
        "fastapi",
        "httpx2",
        "uvicorn",
    )
    with warnings.catch_warnings(action="ignore"):
        return {
            **{name: _version(name) for name in packages},
            "root": "readable" if _accessible(".", os.R_OK | os.X_OK) else "unavailable",
            "sample_runner": "executable"
            if _accessible(_COMMAND[0], os.X_OK)
            else "unavailable",
            "next_step": "Check coverage offline with kinelab preflight PLAN BASELINE CANDIDATE. Optional tools are not required.",
        }
