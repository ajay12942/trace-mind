"""Context-engine worker for the workspace server.

Started by ``codemind-server`` (``python -m codemind.core.context.worker --graph g.json``).
Protocol: newline-delimited JSON on stdin/stdout, one request at a time.

    request : {"id": 7, "op": "slice", "args": {...}}
    response: {"id": 7, "status": 200, "body": {...}}

The first line written is ``{"ready": true, ...}`` once the graph is loaded.
Exits on stdin EOF. Nothing but protocol lines is written to stdout.

Phase 3 operations go to the ContextEngine. Phase 4 operations (``agent.*``,
``ui.*``, ``refresh``, ``status``) go to the AgentService; the analysis manifest is
read from ``<graph>.manifest.json`` next to the graph (or rebuilt from disk).
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from codemind.adapters import default_adapters
from codemind.core.agent.freshness import manifest_from_disk, manifest_path_for
from codemind.core.agent.service import ACTORS, AgentService
from codemind.core.context.engine import ContextEngine
from codemind.core.context.index import ENGINE_VERSION


def _write(out, obj: dict) -> None:
    out.write((json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    out.flush()


def load_service(graph: Path, adapters: list) -> tuple[ContextEngine, AgentService]:
    engine = ContextEngine.from_graph_file(graph, adapters)
    mp = manifest_path_for(graph)
    manifest = json.loads(mp.read_text("utf-8")) if mp.exists() else manifest_from_disk(engine.index.root, adapters)
    return engine, AgentService(engine, adapters, manifest, graph.parent)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="codemind-engine-worker")
    p.add_argument("--graph", required=True)
    args = p.parse_args(argv)
    out = sys.stdout.buffer
    adapters = default_adapters()
    try:
        engine, service = load_service(Path(args.graph), adapters)
    except Exception as exc:  # report and stop: the server then answers 503
        print(f"codemind-engine-worker: cannot load graph: {exc}", file=sys.stderr)
        return 2
    _write(out, {"ready": True, "engine_version": ENGINE_VERSION, "graph_revision": service.fresh.revision})
    for raw in sys.stdin.buffer:
        rid = None
        try:
            req = json.loads(raw.decode("utf-8"))
            rid = req.get("id")
            op = req.get("op", "")
            op_args = req.get("args") or {}
            if op in ACTORS:
                status, body = service.handle(op, op_args)
            else:
                status, body = engine.handle(op, op_args)
        except json.JSONDecodeError:
            status, body = 400, {"error": {"code": "bad_request", "message": "request is not valid JSON"}}
        except Exception:  # a bug in CodeMind: keep serving, log the details to stderr
            traceback.print_exc(file=sys.stderr)
            status, body = 500, {"error": {"code": "internal", "message": "context engine error (see server log)"}}
        _write(out, {"id": rid, "status": status, "body": body})
    return 0


if __name__ == "__main__":
    sys.exit(main())
