"""Scripted MCP client: drives `codemind serve-agent` over stdio like an agent would.

Used by the Phase 4 workflow tests and by the Inspector screenshot script. It is not
an AI agent: the sequence of calls is fixed (a "script"), so results are reproducible.

    python -m codemind.tests.agent_client --root <project> --workflow <name> [--hold]

Prints one JSON object: {"session_log": ..., "calls": [{tool, args, is_error, chars, structured?}]}.
With --hold it keeps the MCP session open until stdin closes (so a UI can inspect an
active session), then disconnects.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Each step: (tool, args). Node ids are resolved at run time from earlier results via "$primary0".
WORKFLOWS: dict[str, list[tuple[str, dict]]] = {
    # FOSSology MCP: the evaluation task (add ID validation to list_uploads / list_jobs / get_job_status)
    "fossology_locate": [
        ("get_map", {}),
        ("get_context_bundle", {"kind": "locate_implementation",
                                "task": "add ID validation to list_uploads, list_jobs and get_job_status following "
                                        "the existing validator conventions"}),
        ("get_function", {"node": "$primary0"}),
        ("get_callers", {"node": "$primary0"}),
        ("get_context_bundle", {"kind": "assess_impact", "task": "change upload id validation",
                                "hints": {"symbols": ["_validate_upload_id"]}}),
        ("get_related", {"node": "$primary0"}),
    ],
    "agent_demo_error": [
        ("get_map", {}),
        ("get_context_bundle", {"kind": "error", "error_text": "$TRACE"}),
        ("get_function", {"node": "$primary0"}),
        ("get_callees", {"node": "$primary0"}),
        ("get_related", {"node": "$primary0"}),
        ("get_file", {"path": "$primary0_file"}),
    ],
}


def _substitute(v, env: dict):
    if isinstance(v, str) and v.startswith("$"):
        return env.get(v[1:], v)
    if isinstance(v, dict):
        return {k: _substitute(x, env) for k, x in v.items()}
    if isinstance(v, list):
        return [_substitute(x, env) for x in v]
    return v


async def run(root: Path, steps: list[tuple[str, dict]], env: dict, hold: bool, python: str) -> dict:
    params = StdioServerParameters(command=python, args=["-m", "codemind.cli.main", "serve-agent", "--root", str(root)],
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out: dict = {"calls": []}
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            out["server"] = {"name": init.serverInfo.name, "version": init.serverInfo.version}
            out["tools"] = [t.name for t in (await s.list_tools()).tools]
            for tool, args in steps:
                args = _substitute(args, env)
                res = await s.call_tool(tool, args)
                text = res.content[0].text if res.content else ""
                sc = res.structuredContent or {}
                prim = sc.get("primary") or []
                if prim and "primary0" not in env:
                    env["primary0"] = prim[0]["id"]
                    env["primary0_file"] = prim[0].get("file")
                out["calls"].append({"tool": tool, "args": args, "is_error": bool(res.isError), "chars": len(text),
                                     "error": json.loads(text).get("error") if res.isError else None})
            if hold:
                print(json.dumps({"holding": True, **out}), flush=True)
                await asyncio.to_thread(sys.stdin.read)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--workflow", required=True, choices=sorted(WORKFLOWS))
    ap.add_argument("--trace", help="Traceback file for error workflows.")
    ap.add_argument("--hold", action="store_true")
    a = ap.parse_args(argv)
    env = {}
    if a.trace:
        env["TRACE"] = Path(a.trace).read_text("utf-8")
    out = asyncio.run(run(Path(a.root).resolve(), WORKFLOWS[a.workflow], env, a.hold, sys.executable))
    if not a.hold:
        print(json.dumps(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
