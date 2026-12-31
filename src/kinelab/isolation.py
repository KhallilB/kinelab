"""Run the fixed preview and training adapters on a macOS host."""

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from .admission import Admission, AdmissionError, Inventory

_RUNTIME = Path("/usr/bin/sandbox-exec")
_ADAPTER = ("/usr/bin/wc", "-l")
_CUT = ("/usr/bin/cut", "-f", "2")
_PROFILE = """
(version 1)
(deny default)
(import "dyld-support.sb")
(allow process-exec (literal (param "ADAPTER")))
(allow file-read* (literal (param "INPUT")))
(allow file-read* file-map-executable (literal (param "ADAPTER")))
(allow file-read* file-write* (subpath (param "OUTPUT")))
"""


class IsolationError(RuntimeError):
    """The host could not complete a restricted preview."""


def count_lines(
    admission: Admission, inventory: Inventory, reader: Callable[[str], bytes]
) -> int:
    """Count newline bytes in one admitted preview source."""
    _require_runtime()
    if inventory.purpose != "preview" or len(inventory.required) != 1:
        raise AdmissionError("restricted_purpose")
    (data,) = admission.use(inventory, reader)
    result = _run(data, extract=False)
    try:
        return int(result.strip().partition(b" ")[0])
    except ValueError:
        raise IsolationError("isolation_unavailable") from None


def _require_runtime() -> None:
    if sys.platform != "darwin" or not _RUNTIME.is_file() or not os.access(_RUNTIME, os.X_OK):
        raise IsolationError("isolation_unavailable")


def _run(data: bytes, *, extract: bool) -> bytes:
    adapter = _CUT if extract else _ADAPTER
    try:
        with TemporaryDirectory(dir="/private/tmp") as folder:
            source = Path(folder) / "input"
            source.write_bytes(data)
            output = Path(folder) / "output"
            output.mkdir()
            result = subprocess.run(
                [
                    _RUNTIME,
                    "-D",
                    f"ADAPTER={adapter[0]}",
                    "-D",
                    f"INPUT={source}",
                    "-D",
                    f"OUTPUT={output}",
                    "-p",
                    _PROFILE,
                    *adapter,
                    source,
                ],
                cwd=output,
                env={},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=True,
            )
            return result.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        raise IsolationError("isolation_unavailable") from None
