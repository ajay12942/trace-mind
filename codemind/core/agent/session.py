"""Agent sessions: one per MCP connection, with a revocable token and a complete call log.

Every tool call is recorded with its inputs, a result summary, the time, its size
(figure 1: CodeMind retrieval consumption) and what it returned (for the Inspector
and its map overlays). Logs are also appended as JSON lines to the per-user state
directory, which is never inside the analysed project.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from codemind.core.agent import wire

MAX_STORED_RESULT_CHARS = 1_000_000
MAX_SESSIONS_KEPT = 32


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def state_dir() -> Path:
    """Per-user CodeMind state directory (outside any project). CODEMIND_STATE_DIR overrides it."""
    env = os.environ.get("CODEMIND_STATE_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "codemind"
    xdg = os.environ.get("XDG_STATE_HOME")
    return Path(xdg) / "codemind" if xdg else Path.home() / ".local" / "state" / "codemind"


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class SessionBusy(Exception):
    pass


class AgentSession:
    def __init__(self, sid: str, token: str, client: dict, project_root: str, log_dir: Path | None):
        self.id = sid
        self.token_sha = _sha(token)
        self.client = client
        self.project_root = project_root
        self.created_at = now_iso()
        self.status = "active"
        self.ended_at: str | None = None
        self.ended_reason: str | None = None
        self.calls: list[dict] = []
        self.results: dict[int, str] = {}
        self.by_tool: dict[str, dict] = {}
        self.by_section = {k: 0 for k in ("source", "relationships", "metadata")}
        self.total_chars = 0
        self.whole_files: dict[str, int] = {}  # path -> chars when first counted
        self.full_nodes: dict[str, int] = {}  # node -> seq first returned in full
        self.relevant_nodes: dict[str, int] = {}  # node -> seq first returned (not in full)
        self.files_seen: dict[str, int] = {}
        self.edges_seen: dict[str, dict] = {}
        self.usage: list[dict] = []
        self.log_path: Path | None = None
        if log_dir is not None:
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                self.log_path = log_dir / f"{sid}.jsonl"
            except OSError:
                self.log_path = None
        self._append({"type": "session_open", "session": sid, "time": self.created_at, "client": client,
                      "project_root": project_root})

    def _append(self, rec: dict) -> None:
        if self.log_path is None:
            return
        try:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass

    # -- recording

    def record(self, tool: str, args: dict, status: str, error_code: str | None, text: str, result: Any,
               summary: str, returned: dict, started: float, whole_file_sizes: dict[str, int]) -> dict:
        seq = len(self.calls) + 1
        m = wire.measure(result, text)
        group = self.by_tool.setdefault(tool, {"calls": 0, "chars": 0, "errors": 0})
        group["calls"] += 1
        group["chars"] += m["chars"]
        if status != "ok":
            group["errors"] += 1
        for k in self.by_section:
            self.by_section[k] += m["sections"][k]["chars"]
        self.total_chars += m["chars"]
        new_files = []
        for path, chars in sorted(whole_file_sizes.items()):
            if path not in self.whole_files:
                self.whole_files[path] = chars
                new_files.append(path)
        for nid in returned.get("full", []):
            self.full_nodes.setdefault(nid, seq)
        for nid in returned.get("relevant", []):
            if nid not in self.full_nodes:
                self.relevant_nodes.setdefault(nid, seq)
        for f in returned.get("files", []):
            self.files_seen.setdefault(f, seq)
        for e in returned.get("edges", []):
            key = f"{e['from']}|{e['to']}|{e['kind']}"
            self.edges_seen.setdefault(key, {**e, "seq": seq})
        entry = {
            "seq": seq, "time": now_iso(), "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "tool": tool, "input": args, "status": status, "error_code": error_code, "summary": summary,
            "sizes": m, "returned": {k: sorted(set(v)) if k != "edges" else len(v) for k, v in returned.items()},
            "whole_files_new": new_files,
        }
        self.calls.append(entry)
        self.results[seq] = text[:MAX_STORED_RESULT_CHARS]
        self._append({"type": "call", "session": self.id, **entry, "result_text": self.results[seq]})
        return entry

    def end(self, reason: str) -> None:
        if self.status == "ended":
            return
        self.status = "ended"
        self.ended_at = now_iso()
        self.ended_reason = reason
        self._append({"type": "session_end", "session": self.id, "time": self.ended_at, "reason": reason})

    def add_usage(self, usage: dict) -> dict:
        rec = {**usage, "imported_at": now_iso(), "seq": len(self.usage) + 1}
        self.usage.append(rec)
        self._append({"type": "usage_import", "session": self.id, **rec})
        return rec

    # -- views

    def figures(self) -> dict:
        """The three token figures, kept separate (never summed or compared here)."""
        est = wire.est_tokens
        wf = sum(self.whole_files.values())
        return {
            "estimator": wire.ESTIMATOR, "estimator_label": wire.ESTIMATOR_LABEL,
            "codemind_retrieval": {
                "label": "What CodeMind returned to the agent",
                "chars": self.total_chars, "est_tokens": est(self.total_chars), "calls": len(self.calls),
                "by_tool": {t: {**v, "est_tokens": est(v["chars"])} for t, v in sorted(self.by_tool.items())},
                "by_section": {k: {"chars": v, "est_tokens": est(v)} for k, v in self.by_section.items()},
            },
            "whole_file_reference": {
                "label": "Size of the complete files containing the returned functions, for scale only",
                "files": len(self.whole_files), "chars": wf, "est_tokens": est(wf),
                "paths": sorted(self.whole_files),
            },
            "agent_reported": {
                "label": "Actual agent consumption, as reported by the agent or provider",
                "available": bool(self.usage), "imports": list(self.usage),
            },
        }

    def summary(self) -> dict:
        return {"id": self.id, "status": self.status, "created_at": self.created_at, "ended_at": self.ended_at,
                "ended_reason": self.ended_reason, "client": self.client, "calls": len(self.calls),
                "chars": self.total_chars, "est_tokens": wire.est_tokens(self.total_chars),
                "log_path": str(self.log_path) if self.log_path else None}

    def detail(self) -> dict:
        return {**self.summary(), "history": list(self.calls), "figures": self.figures(),
                "inspected": [{"node": n, "seq": s} for n, s in sorted(self.full_nodes.items())],
                "relevant": [{"node": n, "seq": s} for n, s in sorted(self.relevant_nodes.items())],
                "files": [{"path": p, "seq": s} for p, s in sorted(self.files_seen.items())],
                "relationships": [v for _, v in sorted(self.edges_seen.items())]}


class AgentSessions:
    """At most one active session per workspace. Tokens are stored hashed."""

    def __init__(self, project_root: str, log_dir: Path | None = None):
        self.project_root = project_root
        self.log_dir = log_dir
        self.sessions: dict[str, AgentSession] = {}

    def active(self) -> AgentSession | None:
        return next((s for s in self.sessions.values() if s.status == "active"), None)

    def open(self, client: dict) -> tuple[AgentSession, str]:
        if self.active() is not None:
            raise SessionBusy(self.active().id)
        sid = "ag-" + secrets.token_hex(6)
        token = secrets.token_urlsafe(32)
        s = AgentSession(sid, token, client, self.project_root, self.log_dir)
        self.sessions[sid] = s
        while len(self.sessions) > MAX_SESSIONS_KEPT:
            oldest = next(k for k, v in self.sessions.items() if v.status == "ended")
            del self.sessions[oldest]
        return s, token

    def by_token(self, token: str | None) -> AgentSession | None:
        if not token:
            return None
        h = _sha(token)
        return next((s for s in self.sessions.values() if secrets.compare_digest(s.token_sha, h)), None)

    def get(self, sid: str) -> AgentSession | None:
        return self.sessions.get(sid)

    def list(self) -> list[dict]:
        return [s.summary() for s in sorted(self.sessions.values(), key=lambda s: s.created_at, reverse=True)]
