import json
import os
import runpy
import socket
import sys
import warnings
from importlib import metadata

import pytest


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_support_preview_redacts_metadata_errors_and_uses_no_network(
    monkeypatch, capsys, recwarn, flags
):
    def version(name):
        if name == "kinelab":
            return "0.1.0.dev0"
        if name == "mcp":
            return "1.0+private-secret"
        if name == "scipy":
            raise OSError("/home/operator/private-secret")
        warnings.warn("/home/operator/private-warning", stacklevel=2)
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "version", version)
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("network"))
    monkeypatch.setattr(sys, "argv", ["diagnostics.py", *flags])
    runpy.run_path("examples/diagnostics.py", run_name="__main__")
    output = capsys.readouterr()
    assert not recwarn.list
    assert not output.err and "private" not in output.out and "operator" not in output.out
    assert "0.1.0.dev0" in output.out and "preflight" in output.out
    if flags:
        report = json.loads(output.out)
        assert report["mcp"] == report["scipy"] == "unknown"
        assert report["duckdb"] == "missing"
    else:
        assert "missing" in output.out and "unknown" in output.out


def test_inaccessible_location_and_runner_do_not_disable_offline_comparison(monkeypatch):
    import subprocess
    from pathlib import Path

    from kinelab.diagnostics import support_preview

    with monkeypatch.context() as scoped:
        scoped.setattr(os, "access", lambda *args: False)
        scoped.setattr(metadata, "version", lambda name: "1.0.0")
        report = support_preview()
        assert report["root"] == "unavailable"
        assert report["sample_runner"] == "unavailable"
    demo = "examples/locomotion-demo/"
    result = subprocess.run(
        [
            str(Path(sys.executable).with_name("kinelab")),
            "preflight",
            demo + "plan.toml",
            demo + "baseline.toml",
            demo + "candidate.toml",
            "--json",
        ],
        check=True,
        capture_output=True,
    )
    assert not result.stderr and json.loads(result.stdout)["status"] == "matched"


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_support_preview_hides_access_failures(monkeypatch, capsys, flags):
    def denied(*args):
        raise OSError("/home/operator/private-secret")

    monkeypatch.setattr(os, "access", denied)
    monkeypatch.setattr(sys, "argv", ["diagnostics.py", *flags])
    runpy.run_path("examples/diagnostics.py", run_name="__main__")
    output = capsys.readouterr()
    assert not output.err and "private" not in output.out
    assert output.out.count("unavailable") == 2
