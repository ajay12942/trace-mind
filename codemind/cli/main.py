"""``codemind`` command line entry point."""

from __future__ import annotations

import argparse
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
    return p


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


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "analyze":
        return analyze(args.path, args.output)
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
