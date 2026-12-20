"""AgentService: the worker side of Phase 4 (sessions, tool calls, Inspector data, refresh).

Operations (dispatched by the worker; the Rust server tags each request with the
credential it checked, as ``_actor``):

  agent.open   {client}                  actor=connect  -> {session_id, session_token, ...}
  agent.call   {token, tool, args}       actor=agent    -> {is_error, text, structured}
  agent.close  {token}                   actor=agent    -> {ended}
  ui.sessions  {}                        actor=ui       -> {sessions, active, graph}
  ui.session   {id}                      actor=ui       -> session detail (history, figures, overlays)
  ui.result    {id, seq}                 actor=ui       -> the exact text returned for one call
  ui.end       {id}                      actor=ui       -> {ended}
  ui.usage     {id, text, name}          actor=ui|cli   -> {usage}
  refresh      {}                        actor=ui|cli   -> refresh report (+ graph_path for the server)
  status       {}                        any            -> {graph_revision, analysed_at, active_session}

Nothing here writes a project file or executes project code.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import jsonschema

from codemind.core.agent import wire
from codemind.core.agent.freshness import Freshness, files_not_analysed
from codemind.core.agent.refresh import reanalyse
from codemind.core.agent.session import AgentSessions, SessionBusy, state_dir
from codemind.core.agent.tools import BY_NAME, PHASE3_ERRORS, Ctx, ToolError, error_body
from codemind.core.agent.usage_import import UsageImportError, parse_usage
from codemind.core.context.index import GraphIndex

ACTORS = {"agent.open": {"connect"}, "agent.call": {"agent"}, "agent.close": {"agent"},
          "ui.sessions": {"ui"}, "ui.session": {"ui"}, "ui.result": {"ui"}, "ui.end": {"ui"},
          "ui.usage": {"ui", "cli"}, "refresh": {"ui", "cli"}, "status": {"ui", "cli", "agent", "connect"}}
STATUS = {"bad_request": 400, "not_found": 404, "forbidden": 403, "too_large": 413, "not_text": 415,
          "session_ended": 401, "session_busy": 409, "refresh_in_progress": 409}


def _file_chars(root: Path, rel: str) -> int:
    try:
        return len((root / rel).read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return 0


class AgentService:
    def __init__(self, engine, adapters: list, manifest: dict, graph_dir: Path | None, log_dir: Path | None = None):
        self.engine = engine
        self.adapters = adapters
        self.root = Path(engine.index.root)
        self.fresh = Freshness(self.root, manifest, adapters)
        self.graph_dir = graph_dir
        self.sessions = AgentSessions(str(self.root), log_dir if log_dir is not None else state_dir() / "sessions")
        self._not_analysed: tuple[str, dict] | None = None
        self._refreshing = False
        self._reloaded: str | None = None

    # -- helpers

    def not_analysed(self) -> dict:
        if self._not_analysed is None or self._not_analysed[0] != self.fresh.revision:
            self._not_analysed = (self.fresh.revision, files_not_analysed(self.root, self.engine.index.files))
        return self._not_analysed[1]

    def graph_info(self) -> dict:
        return {"graph_revision": self.fresh.revision, "analysed_at": self.fresh.analysed_at,
                "languages": sorted(self.engine.index.doc["project"].get("languages") or [])}

    # -- dispatch

    def handle(self, op: str, args: dict) -> tuple[int, dict]:
        actor = args.pop("_actor", None) if isinstance(args, dict) else None
        allowed = ACTORS.get(op)
        if allowed is None:
            return 404, error_body("not_found", f"no such operation: {op}")
        if actor not in allowed:
            return 403, error_body("forbidden", f"{op} is not allowed for this credential")
        fn = getattr(self, "op_" + op.replace(".", "_"))
        try:
            return 200, fn(args)
        except ToolError as exc:
            return STATUS.get(exc.code, 400), error_body(exc.code, str(exc))

    # -- agent

    def op_agent_open(self, a: dict) -> dict:
        client = a.get("client") if isinstance(a.get("client"), dict) else {}
        client = {k: str(v)[:200] for k, v in client.items() if k in ("name", "version", "title")}
        try:
            s, token = self.sessions.open(client)
        except SessionBusy as exc:
            raise ToolError("session_busy", f"agent session {exc} is active") from None
        return {"session_id": s.id, "session_token": token, "project_root": str(self.root), **self.graph_info(),
                "log_path": str(s.log_path) if s.log_path else None}

    def op_agent_close(self, a: dict) -> dict:
        s = self.sessions.by_token(a.get("token"))
        if s is None:
            raise ToolError("session_ended", "unknown or revoked session token")
        s.end("client_disconnected")
        return {"ended": s.id}

    def op_agent_call(self, a: dict) -> dict:
        started = time.perf_counter()
        s = self.sessions.by_token(a.get("token"))
        if s is None:
            raise ToolError("session_ended", "unknown or revoked session token")
        tool = a.get("tool")
        args = a.get("args") if isinstance(a.get("args"), dict) else {}
        if s.status != "active":
            body = error_body("session_ended", f"session {s.id} was ended ({s.ended_reason})")
            return self._finish(s, str(tool), args, body, None, "error refused: session ended", {}, started)
        t = BY_NAME.get(tool)
        if t is None:
            body = error_body("not_found", f"no such tool: {tool}")
            return self._finish(s, str(tool), args, body, None, "unknown tool", {}, started)
        try:
            jsonschema.validate(args, t["inputSchema"])
        except jsonschema.ValidationError as exc:
            where = "/".join(str(p) for p in exc.absolute_path) or "arguments"
            body = error_body("bad_request", f"{where}: {exc.message}")
            return self._finish(s, tool, args, body, None, "invalid arguments", {}, started)
        ctx = Ctx(self.engine, self.fresh, s.id, self.refresh_for_tool, self.not_analysed)
        try:
            result, summary, returned = t["handler"](ctx, dict(args))
        except ToolError as exc:
            return self._finish(s, tool, args, error_body(exc.code, str(exc)), None, f"error: {exc.code}", {}, started)
        except PHASE3_ERRORS as exc:
            code = getattr(exc, "code", "bad_request")
            code = code if code in STATUS else "bad_request"
            return self._finish(s, tool, args, error_body(code, str(exc)), None, f"error: {code}", {}, started)
        return self._finish(s, tool, args, None, result, summary, returned, started)

    def _finish(self, s, tool: str, args: dict, error: dict | None, result: Any, summary: str, returned: dict,
                started: float) -> dict:
        payload = error if error is not None else result
        text = wire.canonical(payload)
        ix = self.engine.index
        fn_ids = set(returned.get("full", [])) | set(returned.get("relevant", []))
        wf_files = {ix.nodes[i]["file"] for i in fn_ids if i in ix.nodes and ix.nodes[i]["file"]}
        sizes = {f: _file_chars(self.root, f) for f in wf_files}
        s.record(tool, args, "error" if error else "ok", error["error"]["code"] if error else None, text, payload,
                 summary, returned, started, sizes)
        out = {"is_error": error is not None, "text": text, "structured": payload}
        if getattr(self, "_reloaded", None):
            out["graph_path"] = self._reloaded
            self._reloaded = None
        return out

    # -- refresh

    def refresh_for_tool(self) -> dict:
        r = self.refresh()
        self._reloaded = r.pop("graph_path")
        return r

    def refresh(self) -> dict:
        if self._refreshing:
            raise ToolError("refresh_in_progress", "a re-analysis is already running")
        self._refreshing = True
        try:
            out_dir = self.graph_dir or (state_dir() / "graphs")
            doc, manifest, path, report = reanalyse(self.root, self.adapters, self.engine.index.doc,
                                                    self.fresh.manifest, out_dir)
            self.engine.index = GraphIndex(doc, self.adapters)
            self.fresh = Freshness(self.root, manifest, self.adapters)
            self._not_analysed = None
            return {**report, "graph_path": str(path)}
        finally:
            self._refreshing = False

    def op_refresh(self, a: dict) -> dict:
        return self.refresh()

    # -- UI

    def op_status(self, a: dict) -> dict:
        act = self.sessions.active()
        return {**self.graph_info(), "active_session": act.id if act else None}

    def op_ui_sessions(self, a: dict) -> dict:
        act = self.sessions.active()
        return {"sessions": self.sessions.list(), "active": act.id if act else None, "graph": self.graph_info()}

    def _session(self, a: dict):
        s = self.sessions.get(str(a.get("id", "")))
        if s is None:
            raise ToolError("not_found", f"no agent session: {a.get('id')}")
        return s

    def op_ui_session(self, a: dict) -> dict:
        s = self._session(a)
        d = s.detail()
        d["graph"] = self.graph_info()
        d["stale_files"] = self.fresh.stale(p["path"] for p in d["files"])
        return d

    def op_ui_result(self, a: dict) -> dict:
        s = self._session(a)
        seq = a.get("seq")
        if not isinstance(seq, int) or seq not in s.results:
            raise ToolError("not_found", f"no call {seq} in session {s.id}")
        return {"session": s.id, "seq": seq, "text": s.results[seq]}

    def op_ui_end(self, a: dict) -> dict:
        s = self._session(a)
        s.end("ended_by_developer")
        return {"ended": s.id}

    def op_ui_usage(self, a: dict) -> dict:
        s = self._session(a)
        text = a.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ToolError("bad_request", "'text' (the usage report content) is required")
        try:
            u = parse_usage(text, str(a.get("name") or ""))
        except UsageImportError as exc:
            raise ToolError("bad_request", f"usage report not recognised: {exc}") from None
        return {"usage": s.add_usage(u)}
