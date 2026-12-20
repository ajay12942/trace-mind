"""Read-only index over a serialised graph document, for the context engine.

Language-neutral: everything language-specific comes from adapters, looked
up by the ``language`` field of nodes. Source files are read as text only.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from codemind.adapters.base import LanguageAdapter, SourceFile, Token

ENGINE_VERSION = "0.1"
CALLABLE = ("function",)
_DUP_SUFFIX = re.compile(r"#\d+$")


def end_line(rng: dict) -> int:
    """Inclusive last line of a graph range (whose end position is exclusive)."""
    (sl, _), (el, ec) = rng["start"], rng["end"]
    return max(sl, el if ec > 0 else el - 1)


def ref(file: str, start: int, end: int) -> dict:
    return {"file": file, "start": start, "end": end}


def edge_view(e: dict) -> dict:
    """An edge exactly as in the graph (from, to, kind, provenance, site, metadata?)."""
    out = {"from": e["from"], "to": e["to"], "kind": e["kind"], "provenance": e["provenance"], "site": e["site"]}
    if e.get("metadata"):
        out["metadata"] = e["metadata"]
    return out


@dataclass(frozen=True)
class Span:
    id: str
    kind: str
    start: int
    end: int  # inclusive


class GraphIndex:
    def __init__(self, doc: dict, adapters: Iterable[LanguageAdapter]):
        self.doc = doc
        self.root = Path(doc["project"]["root"])
        self.adapters = {a.language: a for a in adapters}
        self.nodes: dict[str, dict] = {n["id"]: n for n in doc["nodes"]}
        self.files: dict[str, str] = {}  # rel path -> file node id
        self.spans: dict[str, list[Span]] = {}  # rel path -> function/class spans
        self.out: dict[str, list[dict]] = {}
        self.inc: dict[str, list[dict]] = {}
        self.parent: dict[str, str] = {}
        for n in doc["nodes"]:
            if n["kind"] == "file":
                self.files[n["file"]] = n["id"]
            elif n["kind"] in ("function", "class") and n["range"]:
                self.spans.setdefault(n["file"], []).append(
                    Span(n["id"], n["kind"], n["range"]["start"][0], end_line(n["range"])))
        for e in doc["edges"]:  # already in canonical order
            self.out.setdefault(e["from"], []).append(e)
            self.inc.setdefault(e["to"], []).append(e)
            if e["kind"] == "contains":
                self.parent[e["to"]] = e["from"]
        self._tokens: dict[str, list[Token]] = {}
        self._fold = os.name == "nt"

    # -- nodes

    def node(self, nid: str) -> dict | None:
        return self.nodes.get(nid)

    def qualname(self, nid: str) -> str:
        return _DUP_SUFFIX.sub("", nid.split("::", 1)[1]) if "::" in nid else ""

    def full_name(self, nid: str) -> str:
        """module.qualname, e.g. ``fossology_mcp.validators._validate_folder_id``."""
        n = self.nodes[nid]
        fid = self.files.get(n["file"] or "")
        module = (self.nodes[fid].get("metadata") or {}).get("module", "") if fid else ""
        q = self.qualname(nid)
        return f"{module}.{q}" if module and q else (q or module)

    def node_ref(self, nid: str) -> dict | None:
        n = self.nodes.get(nid)
        if not n or not n["range"] or not n["file"]:
            return None
        return ref(n["file"], n["range"]["start"][0], end_line(n["range"]))

    def functions(self) -> list[str]:
        return sorted(i for i, n in self.nodes.items() if n["kind"] in CALLABLE)

    def innermost(self, rel: str, line: int, kinds: tuple[str, ...] = ("function", "class")) -> Span | None:
        best: Span | None = None
        for s in self.spans.get(rel, ()):
            if s.kind in kinds and s.start <= line <= s.end:
                if best is None or (s.start, -s.end) > (best.start, -best.end):
                    best = s
        return best

    # -- edges

    def edges_out(self, nid: str, kind: str | None = None) -> list[dict]:
        return [e for e in self.out.get(nid, ()) if kind is None or e["kind"] == kind]

    def edges_in(self, nid: str, kind: str | None = None) -> list[dict]:
        return [e for e in self.inc.get(nid, ()) if kind is None or e["kind"] == kind]

    # -- adapters and source text (read only, inside root only)

    def adapter_for(self, nid_or_lang: str) -> LanguageAdapter | None:
        lang = nid_or_lang.split(":", 1)[0]
        return self.adapters.get(lang)

    def tokens(self, rel: str) -> list[Token]:
        if rel not in self._tokens:
            fid = self.files.get(rel)
            adapter = self.adapter_for(fid) if fid else None
            self._tokens[rel] = adapter.tokens(SourceFile(self.root, rel)) if adapter else []
        return self._tokens[rel]

    def read_lines(self, rel: str) -> list[str] | None:
        """The file's lines, or None if unreadable. Only files in the graph.

        Split on "\\n" only (a trailing "\\r" dropped, BOM removed), like the graph's
        parser, the server's /api/source and the UI, so line numbers always agree.
        """
        if rel not in self.files:
            return None
        try:
            data = (self.root / rel).read_bytes()
        except OSError:
            return None
        return split_lines(data.decode("utf-8", errors="replace"))

    def file_sha256(self, rel: str) -> str | None:
        try:
            return hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
        except OSError:
            return None

    def norm_path(self, p: str) -> str:
        p = p.replace("\\", "/")
        return p.lower() if self._fold or re.match(r"^[A-Za-z]:/", p) else p


def split_lines(text: str) -> list[str]:
    text = text.removeprefix("\ufeff")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [l[:-1] if l.endswith("\r") else l for l in lines]


def json_ready(obj: Any) -> Any:
    """Tuples to lists, recursively (output is plain JSON)."""
    if isinstance(obj, dict):
        return {k: json_ready(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_ready(v) for v in obj]
    return obj
