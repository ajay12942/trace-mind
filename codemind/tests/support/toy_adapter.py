"""TEST-ONLY toy adapter. Never shipped, never registered in default_adapters().

It reads `.ts` files with a few regular expressions, under the made-up language tag
"toyscript". It is NOT TypeScript support: it exists only to show that the Phase 4
bundle engine handles whatever languages the graph contains without language-specific
code. Calls are matched by bare name and marked `inferred`.
"""

from __future__ import annotations

import re
from pathlib import Path

from codemind.adapters.base import (COMMON_SKIP_DIRS, LanguageAdapter, ParsedFile, Resolution, SourceFile, Token,
                                    walk_files)
from codemind.core.ir.model import Edge, Graph, Node, Position, Range, Site, make_id

LANG = "toyscript"
FUNC = re.compile(r"^\s*(?:export\s+)?function\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
IDENT = re.compile(r"[A-Za-z_]\w*")
STRING = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|`([^`\n]*)`")


class ToyAdapter(LanguageAdapter):
    language = LANG

    def detect(self, root: Path) -> list[SourceFile]:
        return list(walk_files(root, [".ts"], COMMON_SKIP_DIRS))

    def parse(self, file: SourceFile) -> ParsedFile:
        lines = file.read_bytes().decode("utf-8", errors="replace").splitlines()
        fid = make_id(LANG, file.rel_path)
        nodes = [Node(fid, "file", LANG, file.rel_path.rsplit("/", 1)[-1], file.rel_path,
                      Range(Position(1, 0), Position(len(lines) + 1, 0)))]
        edges, calls = [], []
        starts = [(i, m) for i, l in enumerate(lines) if (m := FUNC.match(l))]
        for k, (i, m) in enumerate(starts):
            end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("}")), len(lines) - 1)
            nid = make_id(LANG, file.rel_path, m.group(1))
            nodes.append(Node(nid, "function", LANG, m.group(1), file.rel_path,
                              Range(Position(i + 1, 0), Position(end + 2, 0)), signature=lines[i].strip().rstrip("{").strip()))
            edges.append(Edge(fid, nid, "contains", "static", None))
            for j in range(i + 1, end + 1):
                for c in CALL.finditer(lines[j]):
                    calls.append((nid, c.group(1), j + 1))
        return ParsedFile(file, nodes, edges, refs=calls)

    def resolve(self, graph: Graph, parsed: list[ParsedFile]) -> Resolution:
        by_name: dict[str, list[str]] = {}
        for n in graph.nodes.values():
            if n.language == LANG and n.kind == "function":
                by_name.setdefault(n.name, []).append(n.id)
        out = Resolution()
        for pf in parsed:
            for src, name, line in pf.refs or []:
                for dst in by_name.get(name, []):
                    out.edges.append(Edge(src, dst, "calls", "inferred", Site(pf.file.rel_path, line),
                                          {"reason": "toy_name_match"}))
        return out

    def entry_points(self, graph: Graph) -> dict[str, str]:
        return {}

    def tokens(self, file: SourceFile) -> list[Token]:
        out = set()
        for i, line in enumerate(file.read_bytes().decode("utf-8", errors="replace").splitlines(), 1):
            for m in STRING.finditer(line):
                out.add(Token("string", next(g for g in m.groups() if g is not None), i))
            for m in IDENT.finditer(STRING.sub("", line)):
                out.add(Token("identifier", m.group(0), i))
        return sorted(out, key=lambda t: (t.line, t.kind, t.text))
