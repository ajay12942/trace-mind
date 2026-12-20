"""Language-neutral graph IR: nodes, edges and the graph container.

Nothing in this module knows about any particular programming language.
Serialisation is deterministic: nodes sort by id, edges by a fixed key, and
JSON is written with sorted keys and a trailing newline.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

SCHEMA_VERSION = "0.1"

NodeKind = Literal["module", "file", "function", "class", "variable", "branch", "loop", "external"]
EdgeKind = Literal["contains", "calls", "imports", "reads", "writes", "returns_to", "raises"]
Provenance = Literal["static", "inferred", "observed"]

EXTERNAL_PATH = "<external>"


def make_id(language: str, rel_path: str, qualified_name: str | None = None) -> str:
    """Build a stable node id: ``language:relative_path[::qualified_name]``."""
    base = f"{language}:{rel_path}"
    return f"{base}::{qualified_name}" if qualified_name else base


def external_id(language: str, qualified_name: str) -> str:
    """Id for a symbol outside the project (stdlib, third-party, unresolved)."""
    return make_id(language, EXTERNAL_PATH, qualified_name)


@dataclass(frozen=True, order=True)
class Position:
    line: int  # 1-based
    col: int  # 0-based, Unicode code points

    def to_json(self) -> list[int]:
        return [self.line, self.col]


@dataclass(frozen=True)
class Range:
    start: Position
    end: Position  # exclusive

    def to_json(self) -> dict[str, Any]:
        return {"start": self.start.to_json(), "end": self.end.to_json()}


@dataclass(frozen=True)
class Site:
    file: str
    line: int

    def to_json(self) -> dict[str, Any]:
        return {"file": self.file, "line": self.line}


@dataclass
class Node:
    id: str
    kind: NodeKind
    language: str
    name: str
    file: str | None
    range: Range | None
    signature: str | None = None
    entry_point: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "language": self.language,
            "name": self.name,
            "file": self.file,
            "range": self.range.to_json() if self.range else None,
            "signature": self.signature,
            "entry_point": self.entry_point,
        }
        if self.metadata:
            out["metadata"] = self.metadata
        return out


@dataclass
class Edge:
    src: str
    dst: str
    kind: EdgeKind
    provenance: Provenance
    site: Site | None
    metadata: dict[str, Any] = field(default_factory=dict)

    def sort_key(self) -> tuple:
        site = (self.site.file, self.site.line) if self.site else ("", 0)
        return (self.src, self.dst, self.kind, site, self.provenance)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "from": self.src,
            "to": self.dst,
            "kind": self.kind,
            "provenance": self.provenance,
            "site": self.site.to_json() if self.site else None,
        }
        if self.metadata:
            out["metadata"] = self.metadata
        return out


@dataclass
class Graph:
    root: str
    languages: set[str] = field(default_factory=set)
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)

    def add_node(self, node: Node) -> None:
        """Add a node; re-adding an id keeps the first one (externals are shared)."""
        self.nodes.setdefault(node.id, node)

    def add_edge(self, edge: Edge) -> None:
        self.edges.append(edge)

    def to_json(self) -> dict[str, Any]:
        # De-duplicate edges that are identical in every serialised field.
        unique: dict[str, Edge] = {}
        for e in self.edges:
            unique.setdefault(json.dumps(e.to_json(), sort_keys=True), e)
        edges = sorted(unique.values(), key=Edge.sort_key)
        return {
            "schema_version": SCHEMA_VERSION,
            "project": {"root": self.root, "languages": sorted(self.languages)},
            "nodes": [self.nodes[k].to_json() for k in sorted(self.nodes)],
            "edges": [e.to_json() for e in edges],
        }

    def dumps(self) -> str:
        return json.dumps(self.to_json(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
