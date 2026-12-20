"""``codemind start``: analyse a project and launch the local workspace server.

The analysis runs in Python (Phase 1). The HTTP API and UI are served by the
Rust binary ``codemind-server``, which binds 127.0.0.1 only. The graph is
written to a temporary directory, never into the analysed project.
"""

from __future__ import annotations

import os
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from codemind.adapters import default_adapters
from codemind.core.agent.freshness import build_with_manifest, write_manifest
from codemind.core.agent.runfile import remove_run_file, write_run_file
from codemind.core.graph.query import summarize
from codemind.core.ir.validate import GraphValidationError, validate_graph

PACKAGE_DIR = Path(__file__).resolve().parents[1]
SERVER_CRATE = PACKAGE_DIR / "server"
STATIC_DIR = PACKAGE_DIR / "web" / "static"
EXE = "codemind-server.exe" if os.name == "nt" else "codemind-server"
READY_PREFIX = "CODEMIND_LISTENING "
READY_TIMEOUT_S = 30


class StartError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def find_server_binary() -> Path:
    """CODEMIND_SERVER env var, then the crate's release/debug build, then PATH."""
    env = os.environ.get("CODEMIND_SERVER")
    if env:
        p = Path(env)
        if p.is_file():
            return p
        raise StartError(f"CODEMIND_SERVER points to a missing file: {env}")
    target = Path(os.environ.get("CARGO_TARGET_DIR", SERVER_CRATE / "target"))
    for profile in ("release", "debug"):
        p = target / profile / EXE
        if p.is_file():
            return p
    found = shutil.which("codemind-server")
    if found:
        return Path(found)
    raise StartError(
        "workspace server binary not found. Build it once with:\n"
        f"    cargo build --release --manifest-path \"{SERVER_CRATE / 'Cargo.toml'}\""
    )


@dataclass
class Server:
    process: subprocess.Popen
    port: int
    address: str  # host:port actually bound

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"

    def stop(self) -> None:
        if self.process.poll() is None:
            try:
                if self.process.stdin:
                    self.process.stdin.close()  # server exits on stdin EOF
                self.process.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                self.process.kill()
                self.process.wait(timeout=5)


def new_secrets() -> dict[str, str]:
    """Phase 4 credentials, passed to the server through its environment (never argv)."""
    return {"CODEMIND_CONNECT_TOKEN": secrets.token_urlsafe(32), "CODEMIND_LOGIN_CODE": secrets.token_urlsafe(24),
            "CODEMIND_UI_SECRET": secrets.token_urlsafe(32)}


def launch_server(root: Path, graph_path: Path, port: int = 0, static_dir: Path | None = STATIC_DIR,
                  engine: bool = True, auth: dict[str, str] | None = None) -> Server:
    binary = find_server_binary()
    cmd = [str(binary), "--graph", str(graph_path), "--root", str(root), "--port", str(port), "--exit-on-stdin-eof"]
    if static_dir is not None:
        cmd += ["--static-dir", str(static_dir)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("CODEMIND_") or k == "CODEMIND_STATE_DIR"}
    env.update(auth or {})
    if engine:
        # The context engine worker runs in this same interpreter, importing this same codemind package.
        cmd += ["--engine-python", sys.executable]
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PACKAGE_DIR.parent), env.get("PYTHONPATH", "")) if p)
        env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        env=env,
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    try:
        while True:
            line = lines.get(timeout=READY_TIMEOUT_S)
            if line is None:
                err = proc.stderr.read().strip() if proc.stderr else ""
                raise StartError(f"workspace server failed to start: {err or 'exited without output'}")
            if line.startswith(READY_PREFIX):
                address = line[len(READY_PREFIX):].strip()
                host, _, port_s = address.rpartition(":")
                if host != "127.0.0.1":
                    proc.kill()
                    raise StartError(f"refusing to run: server bound to {address}, expected 127.0.0.1")
                return Server(proc, int(port_s), address)
    except queue.Empty:
        proc.kill()
        raise StartError(f"workspace server did not become ready within {READY_TIMEOUT_S}s") from None


def _say(msg: str) -> None:
    print(f"codemind: {msg}", file=sys.stderr, flush=True)


def start(path_arg: str, port: int, open_browser: bool) -> int:
    root = Path(path_arg)
    if not root.exists():
        raise StartError(f"path does not exist: {path_arg}")
    if not root.is_dir():
        raise StartError(f"path is not a directory: {path_arg}")
    if not 0 <= port <= 65535:
        raise StartError(f"--port must be between 1 and 65535 (got {port})")
    root = root.resolve()
    find_server_binary()  # fail fast, before the analysis

    _say(f"project detected: {root.as_posix()}")
    graph, report, manifest = build_with_manifest(root, default_adapters())
    if not graph.languages:
        raise StartError(f"no supported source files found under {root.as_posix()} (supported: python)", code=1)
    doc = graph.to_json()
    try:
        validate_graph(doc)
    except GraphValidationError as exc:
        raise StartError(f"internal error: generated graph is invalid: {exc}", code=3) from exc
    s = summarize(doc)
    nk, prov = s["nodes_by_kind"], s["edges_by_provenance"]
    _say(f"languages identified: {', '.join(s['languages'])}")
    _say(f"files indexed: {nk.get('file', 0)}")
    _say(f"functions extracted: {nk.get('function', 0)} (classes: {nk.get('class', 0)})")
    _say(f"dependency graph generated: {len(doc['edges'])} edges "
         f"(static {prov['static']}, inferred {prov['inferred']}, observed {prov['observed']})")
    if report.file_errors:
        _say(f"files with parse problems: {len(report.file_errors)} (partial extraction)")

    workdir = Path(tempfile.mkdtemp(prefix="codemind-"))
    try:
        graph_path = workdir / "graph.json"
        graph_path.write_bytes(graph.dumps().encode("utf-8"))
        write_manifest(graph_path, manifest)
        auth = new_secrets()
        server = launch_server(root, graph_path, port, auth=auth)
        run_file = write_run_file(root, server.url, server.port, server.process.pid, auth["CODEMIND_CONNECT_TOKEN"])
        login = f"{server.url}/auth?code={auth['CODEMIND_LOGIN_CODE']}"
        _say(f"workspace ready (graph {manifest['revision']})")
        _say(f"agents connect with: codemind serve-agent --root \"{root}\"  (run file: {run_file})")
        print(f"Open {server.url}", flush=True)  # unchanged Phase 2 line (read-only workspace)
        if open_browser:
            webbrowser.open(login)
            _say("signed-in link opened in your browser (enables the Agent tab controls)")
        else:
            print(f"Sign in (Agent tab controls, works once): {login}", flush=True)
        try:
            server.process.wait()
        except KeyboardInterrupt:
            _say("stopping")
        finally:
            server.stop()
            remove_run_file(root)
        if server.process.returncode not in (0, None) and server.process.stderr:
            err = server.process.stderr.read().strip()
            if err:
                _say(err)
        return 0
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
