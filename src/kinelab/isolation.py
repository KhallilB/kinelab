"""Run the fixed line-count preview on a macOS host."""

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from .admission import Admission, AdmissionError, Inventory

_RUNTIME = Path("/usr/bin/sandbox-exec")
_ADAPTER = ("/usr/bin/wc", "-l")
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
    if sys.platform != "darwin" or not _RUNTIME.is_file() or not os.access(_RUNTIME, os.X_OK):
        raise IsolationError("isolation_unavailable")
    if inventory.purpose != "preview" or len(inventory.required) != 1:
        raise AdmissionError("restricted_purpose")
    (data,) = admission.use(inventory, reader)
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
                    f"ADAPTER={_ADAPTER[0]}",
                    "-D",
                    f"INPUT={source}",
                    "-D",
                    f"OUTPUT={output}",
                    "-p",
                    _PROFILE,
                    *_ADAPTER,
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
            return int(result.stdout.strip().partition(b" ")[0])
    except (OSError, subprocess.SubprocessError, ValueError):
        raise IsolationError("isolation_unavailable") from None
