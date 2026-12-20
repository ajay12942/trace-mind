"""Phase 4 end to end: `codemind start` + `codemind serve-agent` (MCP over stdio) + the Rust auth layer.

The "agent" is the scripted MCP client in agent_client.py (fixed call sequence), not an AI model.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from codemind.tests import agent_client  # noqa: E402
from codemind.tests.server_utils import ensure_server_binary  # noqa: E402

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]
DEMO = HERE.parents[1] / "examples" / "agent_demo"
TRACE = DEMO / "traces" / "reserve_all.txt"


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(p.relative_to(root).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def http(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json"} if body is not None else {}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=60) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    ensure_server_binary()
    tmp = tmp_path_factory.mktemp("agent_e2e")
    proj = tmp / "agent_demo"
    shutil.copytree(DEMO, proj, ignore=shutil.ignore_patterns("__pycache__", "TRAP_EXECUTED"))
    env = {**os.environ, "CODEMIND_STATE_DIR": str(tmp / "state"), "PYTHONIOENCODING": "utf-8"}
    before = tree_hash(proj)
    proc = subprocess.Popen([sys.executable, "-m", "codemind.cli", "start", str(proj), "--no-open"], cwd=REPO, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [lines.put(x) for x in proc.stdout], daemon=True).start()
    url = login = None
    deadline = time.time() + 90
    while time.time() < deadline and not (url and login):
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if m := re.match(r"Open (http://localhost:\d+)\s*$", line):
            url = m.group(1).replace("localhost", "127.0.0.1")
        if m := re.search(r"(http://localhost:\d+/auth\?code=\S+)", line):
            login = m.group(1).replace("localhost", "127.0.0.1")
    if not (url and login):
        proc.kill()
        pytest.fail(f"workspace did not start: {proc.stderr.read() if proc.stderr else ''}")
    saved = os.environ.get("CODEMIND_STATE_DIR")
    os.environ["CODEMIND_STATE_DIR"] = env["CODEMIND_STATE_DIR"]
    from codemind.core.agent.runfile import read_run_file
    run = read_run_file(proj)
    yield {"url": url, "login": login, "proj": proj, "env": env, "before": before, "run": run, "tmp": tmp}
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    if saved is None:
        os.environ.pop("CODEMIND_STATE_DIR", None)
    else:
        os.environ["CODEMIND_STATE_DIR"] = saved


def run_client(ws, workflow: str, root: Path | None = None) -> dict:
    os.environ["CODEMIND_STATE_DIR"] = ws["env"]["CODEMIND_STATE_DIR"]
    env = {"TRACE": TRACE.read_text("utf-8")}
    steps = agent_client.WORKFLOWS[workflow]
    return asyncio.run(agent_client.run(root or ws["proj"], steps, env, False, sys.executable))


# ------------------------------------------------------------------ auth (Rust layer)


def test_agent_routes_need_the_connect_token(ws):
    u = ws["url"] + "/api/agent/sessions"
    assert http(u, "POST", {})[0] == 401
    assert http(u, "POST", {}, {"Authorization": "Bearer wrong-token-wrong-token"})[0] == 401
    tok = ws["run"]["connect_token"]
    # a browser (any Origin, even our own) can never use agent routes
    assert http(u, "POST", {}, {"Authorization": f"Bearer {tok}", "Origin": ws["url"]})[0] == 403
    # the connect token cannot read Inspector data
    assert http(ws["url"] + "/api/ui/agent/sessions", headers={"Authorization": f"Bearer {tok}"})[0] == 403
    assert http(ws["url"] + "/api/agent/call", "POST", {"tool": "get_map", "args": {}},
                {"Authorization": f"Bearer {tok}"})[0] in (401, 403)


def test_ui_login_cookie(ws):
    assert http(ws["url"] + "/api/ui/agent/sessions")[0] == 401
    bad = ws["login"].rsplit("=", 1)[0] + "=nope"
    assert http(bad)[0] != 303
    st, hdrs, _ = http(ws["login"])
    assert st == 303
    cookie = hdrs.get("Set-Cookie") or hdrs.get("set-cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert http(ws["login"])[0] != 303  # one use only
    c = {"Cookie": cookie.split(";", 1)[0]}
    assert http(ws["url"] + "/api/ui/agent/sessions", headers=c)[0] == 200
    assert http(ws["url"] + "/api/ui/whoami", headers=c)[2] and json.loads(http(ws["url"] + "/api/ui/whoami", headers=c)[2])["authenticated"]
    # UI writes need our Origin (CSRF): missing or foreign Origin refused
    assert http(ws["url"] + "/api/ui/refresh", "POST", {}, c)[0] == 403
    assert http(ws["url"] + "/api/ui/refresh", "POST", {}, {**c, "Origin": "http://evil.example"})[0] == 403
    ws["cookie"] = c


# ------------------------------------------------------------------ MCP workflow


def test_scripted_mcp_workflow(ws):
    out = run_client(ws, "agent_demo_error")
    assert out["server"]["name"] == "codemind"
    assert out["tools"] == ["get_map", "map_error", "get_slice", "get_function", "get_callers", "get_callees",
                            "get_related", "get_file", "get_context_bundle", "refresh_graph"]
    assert [c["is_error"] for c in out["calls"]] == [False] * len(out["calls"]), out["calls"]
    # the session was recorded and closed on disconnect
    c = ws.get("cookie")
    if c:
        st, _, body = http(ws["url"] + "/api/ui/agent/sessions", headers=c)
        sessions = json.loads(body)["sessions"]
        assert sessions and sessions[0]["calls"] == len(out["calls"])
        assert sessions[0]["status"] == "ended"
    logs = list((Path(ws["env"]["CODEMIND_STATE_DIR"]) / "sessions").glob("ag-*.jsonl"))
    assert logs


def test_project_unchanged_and_nothing_executed(ws):
    run_client(ws, "agent_demo_error")
    tok = ws["run"]["connect_token"]
    assert http(ws["url"] + "/api/agent/refresh", "POST", {}, {"Authorization": f"Bearer {tok}"})[0] == 200
    assert tree_hash(ws["proj"]) == ws["before"]
    assert not (ws["proj"] / "TRAP_EXECUTED").exists()


def test_get_map_matches_rust_file_edges(ws):
    os.environ["CODEMIND_STATE_DIR"] = ws["env"]["CODEMIND_STATE_DIR"]

    async def one():
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        p = StdioServerParameters(command=sys.executable, args=["-m", "codemind.cli.main", "serve-agent", "--root",
                                                                str(ws["proj"])], env=ws["env"])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return (await s.call_tool("get_map", {})).structuredContent

    m = asyncio.run(one())
    ours = {(e["from_file"], e["to_file"], e["kind"]): (e["count"], e["static"], e["inferred"]) for e in m["edges"]}
    _, _, body = http(ws["url"] + "/api/file-edges")
    rust = {}
    for e in json.loads(body)["edges"]:
        if e["kind"] in ("calls", "imports"):
            key = (e["from"].split(":", 1)[1], e["to"].split(":", 1)[1], e["kind"])
            rust[key] = (e["count"], e["provenance"]["static"], e["provenance"]["inferred"])
    assert ours == rust


def test_fallback_when_workspace_not_running(ws, tmp_path):
    other = tmp_path / "not_started"
    other.mkdir()
    (other / "a.py").write_text("def f():\n    return 1\n")

    async def one():
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        p = StdioServerParameters(command=sys.executable, args=["-m", "codemind.cli.main", "serve-agent", "--root",
                                                                str(other)], env=ws["env"])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                return len(tools), await s.call_tool("get_map", {})

    n, res = asyncio.run(one())
    assert n == 10 and res.isError
    err = json.loads(res.content[0].text)["error"]
    assert err["code"] == "workspace_not_running" and "codemind start" in err["next_step"]
