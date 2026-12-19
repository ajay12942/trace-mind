"""Helpers for black-box tests of the Rust workspace server."""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from codemind.adapters.python import PythonAdapter
from codemind.cli.start import SERVER_CRATE, StartError, find_server_binary, launch_server
from codemind.core.graph.builder import build_graph

_built = False


def ensure_server_binary() -> Path:
    """Build the release binary once per session (no-op when up to date)."""
    global _built
    if not _built and shutil.which("cargo"):
        subprocess.run(
            ["cargo", "build", "--release", "-q", "--manifest-path", str(SERVER_CRATE / "Cargo.toml")],
            check=True, timeout=900,
        )
        _built = True
    try:
        return find_server_binary()
    except StartError as exc:
        pytest.skip(f"workspace server unavailable: {exc}")


@contextlib.contextmanager
def serve(root: Path, tmp: Path):
    ensure_server_binary()
    graph, _ = build_graph(root, [PythonAdapter()])
    graph_path = tmp / "graph.json"
    graph_path.write_bytes(graph.dumps().encode("utf-8"))
    server = launch_server(root, graph_path, 0, static_dir=None)
    try:
        yield Client(server.port)
    finally:
        server.stop()


class Client:
    def __init__(self, port: int):
        self.port = port
        self.base = f"http://127.0.0.1:{port}"

    def request(self, path: str, method: str = "GET", headers: dict | None = None) -> tuple[int, bytes]:
        req = urllib.request.Request(self.base + path, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    def get(self, path: str, **kw) -> tuple[int, dict]:
        status, body = self.request(path, **kw)
        return status, json.loads(body) if body else {}

    def post(self, path: str, body, headers: dict | None = None, raw: bytes | None = None) -> tuple[int, dict]:
        data = raw if raw is not None else json.dumps(body).encode("utf-8")
        h = {"Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                out = resp.read()
                return resp.status, json.loads(out) if out else {}
        except urllib.error.HTTPError as err:
            out = err.read()
            return err.code, json.loads(out) if out else {}


def q(node_id: str) -> str:
    return urllib.request.quote(node_id, safe="")


def edge_id(e: dict) -> str:
    """Independent re-implementation of the server's edge id formula."""
    site = f"{e['site']['file']}:{e['site']['line']}" if e.get("site") else ""
    key = f"{e['from']}|{e['to']}|{e['kind']}|{site}"
    return "e:" + hashlib.sha1(key.encode()).hexdigest()[:12]
