"""Read-only queries over a serialised graph document (the JSON dict)."""

from __future__ import annotations

from collections import Counter
from typing import Any

Doc = dict[str, Any]


def summarize(doc: Doc) -> dict[str, Any]:
    nodes, edges = doc["nodes"], doc["edges"]
    return {
        "languages": list(doc["project"]["languages"]),
        "nodes_by_kind": dict(sorted(Counter(n["kind"] for n in nodes).items())),
        "edges_by_kind": dict(sorted(Counter(e["kind"] for e in edges).items())),
        "edges_by_provenance": {p: sum(e["provenance"] == p for e in edges) for p in ("static", "inferred", "observed")},
        "entry_points": sorted(n["id"] for n in nodes if n["entry_point"]),
    }


def node(doc: Doc, node_id: str) -> dict[str, Any] | None:
    return next((n for n in doc["nodes"] if n["id"] == node_id), None)


def callees(doc: Doc, node_id: str, provenance: str | None = None) -> list[dict[str, Any]]:
    return [e for e in doc["edges"] if e["kind"] == "calls" and e["from"] == node_id
            and (provenance is None or e["provenance"] == provenance)]


def callers(doc: Doc, node_id: str, provenance: str | None = None) -> list[dict[str, Any]]:
    return [e for e in doc["edges"] if e["kind"] == "calls" and e["to"] == node_id
            and (provenance is None or e["provenance"] == provenance)]


def children(doc: Doc, node_id: str) -> list[str]:
    return [e["to"] for e in doc["edges"] if e["kind"] == "contains" and e["from"] == node_id]
