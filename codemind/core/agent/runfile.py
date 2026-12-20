"""The per-user run file through which `codemind serve-agent` / `codemind refresh` find a running workspace.

Location: <state dir>/run/<sha256(project root)[:16]>.json (never inside the project).
Contents: {root, url, port, pid, connect_token, started_at}. Readable by the current user
only (mode 0600 on POSIX; on Windows the per-user profile directory is already private).
Deleted when `codemind start` exits. The connect token can only open agent sessions,
refresh the graph and import usage; it cannot read Inspector data.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from codemind.core.agent.session import now_iso, state_dir


def run_path(root: Path) -> Path:
    key = hashlib.sha256(str(Path(root).resolve()).lower().encode() if os.name == "nt"
                         else str(Path(root).resolve()).encode()).hexdigest()[:16]
    return state_dir() / "run" / f"{key}.json"


def write_run_file(root: Path, url: str, port: int, pid: int, connect_token: str) -> Path:
    p = run_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(p.parent, 0o700)
    data = {"root": str(Path(root).resolve()), "url": url, "port": port, "pid": pid,
            "connect_token": connect_token, "started_at": now_iso()}
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return p


def read_run_file(root: Path) -> dict | None:
    p = run_path(root)
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def remove_run_file(root: Path) -> None:
    try:
        run_path(root).unlink()
    except OSError:
        pass
