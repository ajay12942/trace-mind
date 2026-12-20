"""`codemind serve-agent`: a stdio MCP server that forwards tool calls to the running workspace.

Stateless bridge. It opens no network listener (stdio only) and talks to the
workspace (`codemind start`) on 127.0.0.1 with the connect token from the per-user
run file. The result text produced by the workspace is passed to the agent
unchanged, so the size CodeMind records is exactly what the agent received.

It never reads or writes project files itself, and never executes anything.
"""

from __future__ import annotations

import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from codemind import __version__
from codemind.core.agent import wire
from codemind.core.agent.runfile import read_run_file, run_path
from codemind.core.agent.tools import SERVER_INSTRUCTIONS, error_body, tool_list

HTTP_TIMEOUT_S = 600


def workspace_post(root: Path, path: str, body: dict, token: str | None = None) -> tuple[int, dict]:
    """POST JSON to the running workspace for ``root``. ``token`` defaults to the connect token.

    Raises ConnectionError when no workspace is running for this project.
    """
    run = read_run_file(root)
    if run is None:
        raise ConnectionError("no run file")
    port = run.get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        raise ConnectionError(f"run file has an unexpected port: {port!r}")
    url = f"http://127.0.0.1:{port}"  # the workspace only ever binds 127.0.0.1
    req = urllib.request.Request(url + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token or run['connect_token']}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route loopback via a proxy
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_S) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, error_body("internal", f"HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionError(str(e)) from None


class Bridge:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.token: str | None = None
        self.session_id: str | None = None
        self.client: dict = {}

    def _post(self, path: str, body: dict, token: str) -> tuple[int, dict]:
        return workspace_post(self.root, path, body, token)

    def _not_running(self) -> dict:
        return {"is_error": True, "text": wire.canonical(error_body(
            "workspace_not_running",
            f"No running CodeMind workspace for {self.root} (looked for {run_path(self.root)}).")),
            "structured": None}

    def _open(self) -> dict | None:
        run = read_run_file(self.root)
        if run is None:
            return self._not_running()
        try:
            status, body = self._post("/api/agent/sessions", {"client": self.client}, run["connect_token"])
        except ConnectionError:
            return self._not_running()
        if status != 200:
            err = body.get("error", {})
            code = err.get("code", "internal")
            return {"is_error": True, "text": wire.canonical(error_body(code, err.get("message", ""))),
                    "structured": None}
        self.token, self.session_id = body["session_token"], body["session_id"]
        print(f"codemind serve-agent: session {self.session_id} for {self.root}", file=sys.stderr, flush=True)
        return None

    def call(self, tool: str, args: dict) -> dict:
        if self.token is None:
            failed = self._open()
            if failed:
                return failed
        try:
            status, body = self._post("/api/agent/call", {"tool": tool, "args": args}, self.token or "")
        except ConnectionError:
            return self._not_running()
        if "text" in body:
            return body
        err = body.get("error", {})
        code = err.get("code", "internal")
        if status == 401:
            code = "session_ended"
        return {"is_error": True, "text": wire.canonical(error_body(code, err.get("message", f"HTTP {status}"))),
                "structured": None}

    def close(self) -> None:
        if self.token:
            try:
                self._post("/api/agent/close", {}, self.token)
            except ConnectionError:
                pass


async def serve(root: Path) -> int:
    from mcp import types
    from mcp.server.lowlevel import NotificationOptions, Server
    from mcp.server.stdio import stdio_server

    bridge = Bridge(root)
    server: Server = Server("codemind", version=__version__, instructions=SERVER_INSTRUCTIONS)
    tools = [types.Tool(name=t["name"], description=t["description"], inputSchema=t["inputSchema"],
                        outputSchema=t["outputSchema"]) for t in tool_list()]

    @server.list_tools()
    async def _list() -> list[types.Tool]:
        return tools

    @server.call_tool(validate_input=False)  # the workspace validates, logs and explains errors
    async def _call(name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
        if not bridge.client:
            try:
                info = server.request_context.session.client_params.clientInfo  # type: ignore[union-attr]
                bridge.client = {"name": info.name, "version": info.version}
            except Exception:  # noqa: BLE001 - client info is optional
                bridge.client = {"name": "unknown"}
        out = await asyncio.to_thread(bridge.call, name, arguments or {})
        return types.CallToolResult(content=[types.TextContent(type="text", text=out["text"])],
                                    structuredContent=None if out["is_error"] else out["structured"],
                                    isError=bool(out["is_error"]))

    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options(NotificationOptions()))
    finally:
        await asyncio.to_thread(bridge.close)
    return 0


def main(root: str) -> int:
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("codemind serve-agent needs the MCP SDK: pip install -e \".[agent]\"", file=sys.stderr)
        return 2
    p = Path(root)
    if not p.is_dir():
        print(f"codemind serve-agent: not a directory: {root}", file=sys.stderr)
        return 2
    return asyncio.run(serve(p))
