"""``codemind`` command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from codemind.adapters import default_adapters
from codemind.core.graph.builder import build_graph
from codemind.core.graph.query import summarize
from codemind.core.ir.validate import GraphValidationError, validate_graph

EXIT_OK, EXIT_NO_LANGUAGE, EXIT_USAGE, EXIT_INVALID_GRAPH = 0, 1, 2, 3


def _err(msg: str) -> None:
    print(f"codemind: error: {msg}", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codemind", description="Language-independent code intelligence graph.")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="Analyse a repository and emit its graph as JSON.")
    a.add_argument("path", nargs="?", default=".", help="Repository root (default: current directory).")
    a.add_argument("--json", action="store_true", help="Emit JSON (the only format in this version; default).")
    a.add_argument("-o", "--output", help="Write the graph to this file (default: stdout).")
    s = sub.add_parser("start", help="Analyse a repository and open the local workspace.")
    s.add_argument("path", nargs="?", default=".", help="Repository root (default: current directory).")
    s.add_argument("--port", type=int, default=0, help="Port on 127.0.0.1 (default: a free port).")
    s.add_argument("--no-open", action="store_true", help="Do not open a browser.")
    m = sub.add_parser("map-error", help="Map an error, traceback or function name to functions in the project.")
    m.add_argument("input", help="File holding the error text, or - to read stdin.")
    m.add_argument("--root", default=".", help="Repository root (default: current directory).")
    m.add_argument("--json", action="store_true", help="Emit the mapping as JSON (default: a short summary).")
    c = sub.add_parser("slice", help="Build the initial context slice for a node id or an error.")
    c.add_argument("target", help="A node id, a file holding error text, or - to read stdin.")
    c.add_argument("--root", default=".", help="Repository root (default: current directory).")
    c.add_argument("--depth", type=int, default=None, help="Caller/callee depth, 0-3 (default 1).")
    c.add_argument("--max-functions", type=int, default=None, help="Function budget, 1-100 (default 12).")
    c.add_argument("--max-lines", type=int, default=None, help="Line budget, 20-5000 (default 300).")
    c.add_argument("--json", action="store_true", help="Emit the slice as JSON (default: a short summary).")
    g = sub.add_parser("serve-agent", help="Serve CodeMind's read-only tools to an MCP agent over stdio "
                                           "(needs a running `codemind start` for the same project).")
    g.add_argument("--root", default=".", help="Repository root (default: current directory).")
    r = sub.add_parser("refresh", help="Re-analyse the project in the running workspace and report what changed.")
    r.add_argument("--root", default=".", help="Repository root (default: current directory).")
    r.add_argument("--json", action="store_true", help="Emit the refresh report as JSON.")
    u = sub.add_parser("usage", help="Agent-reported token usage.")
    usub = u.add_subparsers(dest="usage_command", required=True)
    ui = usub.add_parser("import", help="Attach an agent's own usage report to an agent session.")
    ui.add_argument("file", help="Usage report (Claude Code result/stream JSON, transcript JSONL, or generic JSON).")
    ui.add_argument("--session", required=True, help="Agent session id (ag-...), as shown in the Inspector.")
    ui.add_argument("--root", default=".", help="Repository root (default: current directory).")
    return p


EXIT_NOTHING_MAPPED = 4


def _load_doc(path_arg: str) -> dict | int:
    """Analyse ``path_arg`` and return the validated graph document, or an exit code."""
    root = Path(path_arg)
    if not root.is_dir():
        _err(f"path is not a directory: {path_arg}")
        return EXIT_USAGE
    graph, _ = build_graph(root, default_adapters())
    if not graph.languages:
        _err(f"no supported source files found under {root.resolve().as_posix()} (supported: python)")
        return EXIT_NO_LANGUAGE
    doc = graph.to_json()
    try:
        validate_graph(doc)
    except GraphValidationError as exc:
        _err(f"internal error: generated graph is invalid: {exc}")
        return EXIT_INVALID_GRAPH
    return doc


def _read_input(arg: str) -> str | None:
    if arg == "-":
        return sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        return Path(arg).read_bytes().decode("utf-8", errors="replace")
    except OSError as exc:
        _err(f"cannot read {arg}: {exc}")
        return None


def _emit_json(obj: dict) -> None:
    sys.stdout.buffer.write((json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.flush()


def _short(nid: str | None) -> str:
    return (nid or "").split(":", 1)[-1]


def _print_mapping(r: dict) -> None:
    out = []
    mode = r["input"]["mode"] + (f" ({r['input']['language']})" if r["input"]["language"] else "")
    exc = r["exception"]
    out.append(f"input: {mode}" + (f"   exception: {exc['type']}: {exc['message']}" if exc and exc["type"] else ""))
    if r["frames"]:
        out.append("frames:")
        for f in r["frames"]:
            label = f["certainty"] or f["status"]
            where = f"{f['resolved_file'] or f['file']}:{f['line']}"
            tail = (f" -> {', '.join(_short(m) for m in f['matches'])}" if f["matches"]
                    else f"  ({f['external_reason']})" if f["external_reason"] else "")
            out.append(f"  #{f['index']:<2} {label:<10} {where}  in {f['function']}{tail}")
    else:
        out.append("matches:")
        for m in r["matches"]:
            score = f" {m['score']:.3f}" if m["score"] is not None else ""
            out.append(f"  {m['certainty']}{score}  {_short(m['node'])}")
    for u in r["unmatched"]:
        out.append(f"unmatched: {u.get('reason')}  {u.get('file') or u.get('query') or ''}"
                   + (f":{u['line']}" if u.get("line") else ""))
    for s in r["call_path"]["steps"]:
        out.append(f"call path: {_short(s['from'])} -> {_short(s['to'])}  ({s['edge']['provenance']}, "
                   f"line {s['edge']['site']['line']})")
    for g in r["call_path"]["gaps"]:
        out.append(f"call path gap: {_short(g['from'])} -> {_short(g['to'])}  ({g['reason']})")
    print("\n".join(out))


def _print_slice(s: dict) -> None:
    out = [f"slice: {s['totals']['items']} items, {s['totals']['functions']} functions, "
           f"{s['totals']['lines']} lines, {s['totals']['cut']} cut"]
    for it in s["items"]:
        r = it["ref"]
        via = f"  via {it['via']['kind']} ({it['via']['provenance']})" if it["via"] else ""
        cert = f"  [{it['certainty']}]" if it["certainty"] else ""
        out.append(f"  {it['kind']:<15} {','.join(it['reason']):<24} {r['file']}:{r['start']}-{r['end']}"
                   f"  {_short(it['node'])}{cert}{via}")
    for c in s["cut"]:
        out.append(f"  cut ({c['limit']}): {c['key']}")
    print("\n".join(out))


def map_error_cmd(args) -> int:
    from codemind.core.context import MappingError, map_error
    from codemind.core.context.index import GraphIndex

    doc = _load_doc(args.root)
    if isinstance(doc, int):
        return doc
    text = _read_input(args.input)
    if text is None:
        return EXIT_USAGE
    try:
        result = map_error(GraphIndex(doc, default_adapters()), text=text)
    except MappingError as exc:
        _err(str(exc))
        return EXIT_USAGE
    _emit_json(result) if args.json else _print_mapping(result)
    return EXIT_OK if result["matches"] else EXIT_NOTHING_MAPPED


def slice_cmd(args) -> int:
    from codemind.core.context.index import GraphIndex
    from codemind.core.context.slice import SliceError, slice_for

    doc = _load_doc(args.root)
    if isinstance(doc, int):
        return doc
    index = GraphIndex(doc, default_adapters())
    budget = {"depth": args.depth, "max_functions": args.max_functions, "max_lines": args.max_lines}
    try:
        if args.target in index.nodes:
            result = slice_for(index, node=args.target, **budget)
        else:
            text = _read_input(args.target)
            if text is None:
                return EXIT_USAGE
            result = slice_for(index, text=text, **budget)
    except SliceError as exc:
        _err(str(exc))
        return EXIT_USAGE
    _emit_json(result) if args.json else _print_slice(result)
    return EXIT_OK if result["items"] else EXIT_NOTHING_MAPPED


def analyze(path_arg: str, output: str | None) -> int:
    root = Path(path_arg)
    if not root.exists():
        _err(f"path does not exist: {path_arg}")
        return EXIT_USAGE
    if not root.is_dir():
        _err(f"path is not a directory: {path_arg}")
        return EXIT_USAGE
    out_path = Path(output) if output else None
    if out_path is not None and not out_path.parent.resolve().is_dir():
        _err(f"output directory does not exist: {out_path.parent}")
        return EXIT_USAGE

    graph, report = build_graph(root, default_adapters())
    if not graph.languages:
        _err(f"no supported source files found under {root.resolve().as_posix()} (supported: python)")
        return EXIT_NO_LANGUAGE

    doc = graph.to_json()
    try:
        validate_graph(doc)
    except GraphValidationError as exc:  # a bug in CodeMind, not in the user's input
        _err(f"internal error: generated graph is invalid: {exc}")
        return EXIT_INVALID_GRAPH

    data = graph.dumps().encode("utf-8")
    if out_path is None:
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
    else:
        out_path.write_bytes(data)  # bytes: identical output on every OS (no CRLF translation)

    s = summarize(doc)
    nk, prov = s["nodes_by_kind"], s["edges_by_provenance"]
    lines = [
        f"languages: {', '.join(s['languages'])}",
        f"files indexed: {nk.get('file', 0)}   functions: {nk.get('function', 0)}   "
        f"classes: {nk.get('class', 0)}   externals: {nk.get('external', 0)}",
        f"edges: {len(doc['edges'])}  (static {prov['static']}, inferred {prov['inferred']}, observed {prov['observed']})  "
        + "  ".join(f"{k} {v}" for k, v in s["edges_by_kind"].items()),
        f"entry points: {len(s['entry_points'])}",
    ]
    if report.file_errors:
        lines.append(f"files with parse problems: {len(report.file_errors)} (partial extraction)")
    if out_path is not None:
        lines.append(f"wrote {out_path}")
    for line in lines:
        print(f"codemind: {line}", file=sys.stderr)
    return EXIT_OK


EXIT_NOT_RUNNING = 5


def _workspace(root_arg: str, path: str, body: dict) -> dict | int:
    from codemind.agent.serve import workspace_post

    root = Path(root_arg)
    if not root.is_dir():
        _err(f"path is not a directory: {root_arg}")
        return EXIT_USAGE
    try:
        status, resp = workspace_post(root.resolve(), path, body)
    except ConnectionError:
        _err(f"no running CodeMind workspace for {root.resolve()}; run `codemind start {root_arg}` first")
        return EXIT_NOT_RUNNING
    if status != 200:
        err = resp.get("error", {})
        _err(f"{err.get('code', status)}: {err.get('message', '')}")
        return EXIT_USAGE
    return resp


def refresh_cmd(args) -> int:
    rep = _workspace(args.root, "/api/agent/refresh", {})
    if isinstance(rep, int):
        return rep
    if args.json:
        _emit_json(rep)
        return EXIT_OK
    gc, f = rep["graph_change"], rep["files"]
    n, e = gc["nodes"], gc["edges"]
    print(f"graph revision: {rep['graph_revision_before']} -> {rep['graph_revision_after']}"
          f"{'' if rep['changed'] else '  (unchanged)'}   {rep['duration_ms']} ms")
    print(f"files: {f['analysed']} analysed, +{len(f['added'])} -{len(f['removed'])} ~{len(f['modified'])}")
    print(f"nodes: +{len(n['added'])} -{len(n['removed'])} ~{len(n['changed'])}   "
          f"edges: +{e['added']['total']} -{e['removed']['total']}")
    for s in rep.get("stale_files_after", []):
        print(f"stale after refresh: {s['path']} ({s['reason']})")
    print(rep["statement"])
    return EXIT_OK


def usage_import_cmd(args) -> int:
    text = _read_input(args.file)
    if text is None:
        return EXIT_USAGE
    rep = _workspace(args.root, "/api/agent/usage", {"id": args.session, "text": text, "name": Path(args.file).name})
    if isinstance(rep, int):
        return rep
    _emit_json(rep["usage"])
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve-agent":
        from codemind.agent.serve import main as serve_main

        return serve_main(args.root)
    if args.command == "refresh":
        return refresh_cmd(args)
    if args.command == "usage":
        return usage_import_cmd(args)
    if args.command == "analyze":
        return analyze(args.path, args.output)
    if args.command == "map-error":
        return map_error_cmd(args)
    if args.command == "slice":
        return slice_cmd(args)
    if args.command == "start":
        from codemind.cli.start import StartError, start

        try:
            return start(args.path, args.port, not args.no_open)
        except StartError as exc:
            _err(str(exc))
            return exc.code
    return EXIT_USAGE  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
