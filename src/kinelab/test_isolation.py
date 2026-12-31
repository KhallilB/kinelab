import socket
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from kinelab import isolation
from kinelab.admission import Admission, AdmissionError, Policy, Source


@pytest.fixture
def approved():
    source = Source(
        "sample",
        sha256(b"a\nb\n").hexdigest(),
        frozenset({"preview"}),
        frozenset({"person-a"}),
        "development",
        (),
    )
    policy = Policy("v1", source.participants, (source,))
    gate = Admission(lambda: policy, lambda _: source.sha256)
    return gate, gate.approve(("sample",), "preview", "development")


def test_missing_runtime_starts_nothing_and_reads_no_input(approved, monkeypatch):
    monkeypatch.setattr(isolation, "_RUNTIME", Path("/missing/sandbox-exec"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("process started"))
    with pytest.raises(isolation.IsolationError, match="isolation_unavailable"):
        isolation.count_lines(*approved, lambda _: pytest.fail("input read"))


mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file(),
    reason="requires the macOS sandbox",
)


@mac
def test_counts_only_admitted_bytes(approved):
    assert isolation.count_lines(*approved, lambda _: b"a\nb\n") == 2
    with pytest.raises(AdmissionError, match="stale_input"):
        isolation.count_lines(*approved, lambda _: b"changed")


@mac
def test_sandbox_denies_unrelated_files_input_writes_and_network(approved, monkeypatch):
    probe = r"""
        #include <arpa/inet.h>
        #include <assert.h>
        #include <errno.h>
        #include <stdio.h>
        #include <stdlib.h>
        #include <unistd.h>

        int main(int argc, char **argv) {
            FILE *input = fopen(argv[3], "r");
            assert(input && fgetc(input) == 'a');
            assert(fopen("result", "w"));
            assert(symlink(argv[1], "link") == 0);
            assert(!fopen(argv[1], "r") && errno == EPERM);
            assert(!fopen("link", "r") && errno == EPERM);
            assert(!fopen(argv[3], "w") && errno == EPERM);
            struct sockaddr_in addr = {
                .sin_family = AF_INET, .sin_port = htons(atoi(argv[2])),
                .sin_addr.s_addr = htonl(INADDR_LOOPBACK)
            };
            int fd = socket(AF_INET, SOCK_STREAM, 0);
            assert(fd >= 0);
            assert(connect(fd, (struct sockaddr *)&addr, sizeof(addr)) == -1 && errno == EPERM);
            puts("2");
        }
    """
    with TemporaryDirectory(dir="/private/tmp") as folder, socket.socket() as listener:
        sentinel = Path(folder) / "sentinel"
        sentinel.write_bytes(b"outside")
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        executable = Path(folder) / "probe"
        subprocess.run(
            ["/usr/bin/cc", "-x", "c", "-", "-o", executable],
            input=probe,
            text=True,
            check=True,
        )
        command = (str(executable), str(sentinel), str(port))
        monkeypatch.setattr(isolation, "_ADAPTER", command)
        assert isolation.count_lines(*approved, lambda _: b"a\nb\n") == 2


@mac
def test_rejected_profile_stops_without_fallback_or_diagnostics(approved, monkeypatch, capfd):
    monkeypatch.setattr(isolation, "_PROFILE", "(invalid)")
    with pytest.raises(isolation.IsolationError, match="isolation_unavailable"):
        isolation.count_lines(*approved, lambda _: b"a\nb\n")
    assert capfd.readouterr() == ("", "")
