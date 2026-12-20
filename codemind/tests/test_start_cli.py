"""`codemind start`: prints an address that responds, binds to localhost only."""

from __future__ import annotations

import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from codemind.cli.main import main
from codemind.tests.conftest import EXAMPLE
from codemind.tests.server_utils import ensure_server_binary

REPO = Path(__file__).resolve().parents[2]


def non_loopback_ip() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent for UDP connect
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith("127.") else ip


@pytest.fixture
def started():
    ensure_server_binary()
    proc = subprocess.Popen(
        [sys.executable, "-m", "codemind.cli", "start", str(EXAMPLE), "--no-open"],
        cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout], daemon=True).start()
    url = None
    deadline = time.time() + 60
    while time.time() < deadline and url is None:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if line.startswith("Open http://localhost:"):
            url = line.split()[1]
    if url is None:
        proc.kill()
        pytest.fail(f"no address printed: {proc.stderr.read() if proc.stderr else ''}")
    yield proc, url
    if proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=10)


def test_start_prints_address_that_responds(started):
    proc, url = started
    with urllib.request.urlopen(url.replace("localhost", "127.0.0.1") + "/api/health", timeout=10) as resp:
        assert resp.status == 200
    with urllib.request.urlopen(url + "/", timeout=10) as resp:
        assert resp.status == 200 and b"<" in resp.read(200)


def test_start_progress_summary(started):
    proc, _ = started
    proc.terminate()
    proc.wait(timeout=10)
    err = proc.stderr.read()
    for step in ["project detected", "languages identified: python", "files indexed: 5",
                 "functions extracted: 11", "dependency graph generated", "workspace ready"]:
        assert step in err, err


def test_binds_to_localhost_only(started):
    _, url = started
    port = int(url.rsplit(":", 1)[1])
    ip = non_loopback_ip()
    if ip is None:
        pytest.skip("machine has no non-loopback IPv4 address")
    with pytest.raises(OSError):
        socket.create_connection((ip, port), timeout=2).close()
    socket.create_connection(("127.0.0.1", port), timeout=2).close()


def test_server_stops_with_cli(started):
    proc, url = started
    port = int(url.rsplit(":", 1)[1])
    proc.terminate()  # the server child sees stdin EOF and exits
    proc.wait(timeout=10)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            time.sleep(0.3)
        except OSError:
            return
    pytest.fail("server kept running after codemind start exited")


@pytest.mark.parametrize(
    "args, code, message",
    [
        (["start", "does/not/exist", "--no-open"], 2, "path does not exist"),
        (["start", str(EXAMPLE), "--port", "70000", "--no-open"], 2, "--port"),
    ],
)
def test_start_invalid_input(args, code, message, capsys):
    assert main(args) == code
    assert message in capsys.readouterr().err


def test_start_no_python(tmp_path, capsys):
    ensure_server_binary()
    (tmp_path / "notes.txt").write_text("hi")
    assert main(["start", str(tmp_path), "--no-open"]) == 1
    assert "no supported source files" in capsys.readouterr().err
