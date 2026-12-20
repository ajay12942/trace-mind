"""Helpers for Phase 4 tests: an in-process AgentService over a freshly analysed project."""

from __future__ import annotations

from pathlib import Path

from codemind.adapters import default_adapters
from codemind.core.agent.freshness import build_with_manifest, write_manifest
from codemind.core.context.worker import load_service


class Agent:
    """One agent session on an in-process service (same code path as the worker)."""

    def __init__(self, root: Path, tmp: Path, adapters: list | None = None):
        self.adapters = adapters or default_adapters()
        g, _, man = build_with_manifest(root, self.adapters)
        tmp.mkdir(parents=True, exist_ok=True)
        gp = tmp / "graph.json"
        gp.write_bytes(g.dumps().encode("utf-8"))
        write_manifest(gp, man)
        self.engine, self.svc = load_service(gp, self.adapters)
        st, body = self.svc.handle("agent.open", {"_actor": "connect", "client": {"name": "pytest"}})
        assert st == 200, body
        self.session_id, self.token = body["session_id"], body["session_token"]

    def call(self, tool: str, args: dict | None = None) -> dict:
        st, out = self.svc.handle("agent.call", {"_actor": "agent", "token": self.token, "tool": tool, "args": args or {}})
        assert st == 200, out
        return out

    def ok(self, tool: str, args: dict | None = None) -> dict:
        out = self.call(tool, args)
        assert not out["is_error"], out["text"]
        return out["structured"]

    def ui(self, op: str, **args) -> tuple[int, dict]:
        return self.svc.handle(op, {"_actor": "ui", **args})
