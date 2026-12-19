"""Initial context slice: a small, deterministic investigation aid. Language-neutral.

The slice carries signatures and short excerpts plus a source reference for
every item, never whole function bodies (those come from retrieval). Every
item traces back to a graph node or edge, or to source text; every item says
why it is there (``reason``), where it is (``ref``) and which graph edge
brought it in (``via``, with that edge's provenance).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from codemind.core.context.index import ENGINE_VERSION, GraphIndex, edge_view, ref
from codemind.core.context.mapping import MappingError
from codemind.core.context.retrieval import import_end, reads_closure

DEFAULTS = {"depth": 1, "max_functions": 12, "max_lines": 300}
LIMITS = {"depth": (0, 3), "max_functions": (1, 100), "max_lines": (20, 5000)}
EXCERPT_CONTEXT = 3
CANDIDATE_FOCUS = 3
GROUPS = ("error_location", "call_path", "focus", "caller", "callee", "constant", "import")
FUNCTION_KINDS = ("function", "class")


class SliceError(ValueError):
    pass


@dataclass
class _Item:
    key: str
    kind: str
    group: str
    node: str | None
    ref: dict
    via: dict | None
    depth: int
    lines: int
    reasons: list[str] = field(default_factory=list)
    certainty: str | None = None
    signature: str | None = None
    text: str | None = None
    highlight_line: int | None = None

    def counts_as_function(self, index: GraphIndex) -> bool:
        return self.kind == "function" and index.nodes[self.node]["kind"] in FUNCTION_KINDS

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key, "kind": self.kind, "node": self.node,
            "reason": sorted(set(self.reasons), key=GROUPS.index),
            "certainty": self.certainty, "ref": self.ref, "via": self.via, "depth": self.depth, "lines": self.lines,
        }
        if self.signature is not None:
            out["signature"] = self.signature
        if self.text is not None:
            out["text"] = self.text
        if self.highlight_line is not None:
            out["highlight_line"] = self.highlight_line
        return out


def params(depth=None, max_functions=None, max_lines=None) -> dict[str, int]:
    out = {}
    for name, value in (("depth", depth), ("max_functions", max_functions), ("max_lines", max_lines)):
        v = DEFAULTS[name] if value is None else value
        lo, hi = LIMITS[name]
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise SliceError(f"'{name}' must be an integer between {lo} and {hi}")
        out[name] = v
    return out


# --------------------------------------------------------------------------- mapping validation


def validate_mapping(index: GraphIndex, mapping: Any) -> dict:
    """Re-check a mapping supplied by a caller: every node, frame and edge must exist in the graph."""
    if not isinstance(mapping, dict) or not isinstance(mapping.get("matches"), list):
        raise SliceError("'mapping' must be a mapping result (with 'matches')")
    for m in mapping["matches"]:
        nid = m.get("node") if isinstance(m, dict) else None
        if not isinstance(nid, str) or nid not in index.nodes or index.nodes[nid]["kind"] == "external":
            raise SliceError(f"mapping refers to a node not in the graph: {nid!r}")
        if m.get("certainty") not in ("direct", "symbol", "candidate", "selected"):
            raise SliceError(f"bad certainty for {nid}: {m.get('certainty')!r}")
    for f in mapping.get("frames") or []:
        if not isinstance(f, dict) or f.get("certainty") != "direct":
            continue
        rel, line, nodes = f.get("resolved_file"), f.get("line"), f.get("matches") or []
        if rel not in index.files or not isinstance(line, int) or line < 1:
            raise SliceError(f"mapping frame refers to a file not in the graph: {rel!r}")
        for nid in nodes:
            if nid not in index.nodes or index.nodes[nid]["file"] != rel:
                raise SliceError(f"mapping frame node does not belong to {rel}: {nid!r}")
    graph_edges = {json.dumps(edge_view(e), sort_keys=True) for e in index.doc["edges"]}
    for s in (mapping.get("call_path") or {}).get("steps") or []:
        if json.dumps(s.get("edge"), sort_keys=True) not in graph_edges:
            raise SliceError("mapping call path contains an edge that is not in the graph")
    return mapping


# --------------------------------------------------------------------------- builder


def build_slice(index: GraphIndex, mapping: dict, depth: int | None = None, max_functions: int | None = None,
                max_lines: int | None = None) -> dict[str, Any]:
    p = params(depth, max_functions, max_lines)
    validate_mapping(index, mapping)
    matches = mapping["matches"]
    certainty = {m["node"]: m["certainty"] for m in matches}
    focus = [m["node"] for m in matches if m["certainty"] != "candidate"]
    focus += [m["node"] for m in matches if m["certainty"] == "candidate"][:CANDIDATE_FOCUS]
    focus = list(dict.fromkeys(focus))

    groups: dict[str, list[_Item]] = {g: [] for g in GROUPS}

    # 1. error locations: innermost frame first
    for f in sorted((f for f in mapping.get("frames") or [] if f.get("certainty") == "direct"),
                    key=lambda f: -f["index"]):
        item = _excerpt(index, f["resolved_file"], f["line"], (f.get("matches") or [None])[0])
        if item is not None:
            groups["error_location"].append(item)

    # 2. call path, innermost (where the error was raised) first, so a tight budget keeps it
    path_nodes: list[tuple[str, dict | None]] = []
    for s in (mapping.get("call_path") or {}).get("steps") or []:
        if not path_nodes or path_nodes[-1][0] != s["from"]:
            path_nodes.append((s["from"], None))
        path_nodes.append((s["to"], s["edge"]))
    for nid, via in reversed(path_nodes):
        groups["call_path"].append(_function_item(index, nid, "call_path", via, 0, certainty.get(nid)))

    # 3. focus
    for nid in focus:
        groups["focus"].append(_function_item(index, nid, "focus", None, 0, certainty.get(nid)))

    core = list(dict.fromkeys([n for n, _ in path_nodes] + focus))

    # 4./5. callers and callees, breadth first up to depth
    for group, direction in (("caller", "in"), ("callee", "out")):
        frontier, seen = list(focus), set(focus)
        for level in range(1, p["depth"] + 1):
            nxt: list[str] = []
            for nid in frontier:
                for other, e in _neighbours(index, nid, direction):
                    if index.nodes[other]["kind"] == "external":
                        continue
                    groups[group].append(_function_item(index, other, group, edge_view(e), level, certainty.get(other)))
                    if other not in seen:
                        seen.add(other)
                        nxt.append(other)
            frontier = sorted(nxt)

    # 6./7. constants and imports used by the core functions, and what those constants' definitions use
    externals: set[str] = set()
    for nid in core:
        for e in index.edges_out(nid, "calls"):
            if index.nodes[e["to"]]["kind"] == "external":
                externals.add(e["to"])
    for e, depth in reads_closure(index, core):
        tgt = index.nodes[e["to"]]
        if tgt["kind"] == "external":
            externals.add(e["to"])
        meta = e.get("metadata") or {}
        if tgt["kind"] == "variable":
            groups["constant"].append(_constant_item(index, e["to"], edge_view(e), depth))
        if meta.get("via") == "import":
            item = _import_item(index, index.nodes[e["from"]]["file"], meta["import_line"], edge_view(e), depth)
            if item is not None:
                groups["import"].append(item)

    for g in ("constant", "import"):  # by source position (the first edge per key wins in the budget pass)
        groups[g].sort(key=lambda it: (it.ref["file"], it.ref["start"], it.key))
    items, cut = _apply_budget(index, groups, p)
    item_nodes = {i.node for i in items if i.node}
    relationships = [edge_view(e) for e in index.doc["edges"]
                     if e["kind"] in ("calls", "reads", "imports") and e["from"] in item_nodes and e["to"] in item_nodes]
    return {
        "engine_version": ENGINE_VERSION,
        "focus": focus,
        "params": p,
        "items": [i.to_json() for i in items],
        "relationships": relationships,
        "external_dependencies": sorted(externals),
        "cut": cut,
        "totals": {"items": len(items), "functions": sum(i.counts_as_function(index) for i in items),
                   "lines": sum(i.lines for i in items), "cut": len(cut)},
    }


def _neighbours(index: GraphIndex, nid: str, direction: str) -> list[tuple[str, dict]]:
    """One edge per neighbour: static before inferred, then graph order; sorted by (provenance, id)."""
    edges = index.edges_in(nid, "calls") if direction == "in" else index.edges_out(nid, "calls")
    best: dict[str, dict] = {}
    for e in edges:
        other = e["from"] if direction == "in" else e["to"]
        if other == nid:
            continue
        if other not in best or (best[other]["provenance"] != "static" and e["provenance"] == "static"):
            best[other] = e
    return sorted(best.items(), key=lambda kv: (kv[1]["provenance"] != "static", kv[0]))


def _function_item(index: GraphIndex, nid: str, group: str, via: dict | None, depth: int,
                   certainty: str | None) -> _Item:
    n = index.nodes[nid]
    sig = n.get("signature") or n["name"]
    kind = "function" if n["kind"] in FUNCTION_KINDS else ("module" if n["kind"] == "file" else n["kind"])
    return _Item(f"node:{nid}", kind, group, nid,
                 index.node_ref(nid), via, depth, sig.count("\n") + 1, [group], certainty, sig)


def _lines_text(index: GraphIndex, rel: str, start: int, end: int) -> tuple[str, int, int] | None:
    lines = index.read_lines(rel)
    if lines is None or not lines:
        return None
    start, end = max(1, start), min(len(lines), end)
    if start > end:
        return None
    return "\n".join(lines[start - 1:end]), start, end


def _excerpt(index: GraphIndex, rel: str, line: int, nid: str | None) -> _Item | None:
    got = _lines_text(index, rel, line - EXCERPT_CONTEXT, line + EXCERPT_CONTEXT)
    if got is None:
        return None
    text, s, e = got
    return _Item(f"error_location:{rel}:{line}", "error_location", "error_location", nid, ref(rel, s, e), None, 0,
                 e - s + 1, ["error_location"], "direct", None, text, line)


def _constant_item(index: GraphIndex, vid: str, via: dict, depth: int) -> _Item:
    r = index.node_ref(vid)
    got = _lines_text(index, r["file"], r["start"], r["end"])
    text = got[0] if got else index.nodes[vid].get("signature")
    return _Item(f"node:{vid}", "constant", "constant", vid, r, via, depth, r["end"] - r["start"] + 1, ["constant"],
                 None, index.nodes[vid].get("signature"), text)


def _import_item(index: GraphIndex, rel: str, line: int, via: dict, depth: int) -> _Item | None:
    got = _lines_text(index, rel, line, import_end(index, rel, line))
    if got is None:
        return None
    text, s, e = got
    return _Item(f"import:{rel}:{line}", "import", "import", None, ref(rel, s, e), via, depth, e - s + 1, ["import"],
                 None, None, text)


def _apply_budget(index: GraphIndex, groups: dict[str, list[_Item]], p: dict) -> tuple[list[_Item], list[dict]]:
    placed: dict[str, _Item] = {}
    cut: dict[str, dict] = {}
    items: list[_Item] = []
    functions = lines = 0
    for g in GROUPS:
        stopped: str | None = None
        for it in groups[g]:
            if it.key in placed:
                placed[it.key].reasons.extend(it.reasons)
                continue
            if it.key in cut:
                cut[it.key]["reason"] = sorted(set(cut[it.key]["reason"]) | set(it.reasons), key=GROUPS.index)
                continue
            is_fn = it.counts_as_function(index)
            limit = stopped
            if limit is None and is_fn and functions + 1 > p["max_functions"]:
                limit = "max_functions"
            if limit is None and lines + it.lines > p["max_lines"]:
                limit = "max_lines"
            if limit is not None:
                stopped = stopped or limit
                cut[it.key] = {"key": it.key, "kind": it.kind, "node": it.node, "reason": list(it.reasons),
                               "ref": it.ref, "lines": it.lines, "limit": limit}
                continue
            placed[it.key] = it
            items.append(it)
            functions += is_fn
            lines += it.lines
    return items, list(cut.values())


# --------------------------------------------------------------------------- convenience


def slice_for(index: GraphIndex, text: str | None = None, node: str | None = None, mapping: dict | None = None,
              **budget) -> dict[str, Any]:
    """Slice from raw input (text or node; the mapping is computed here) or from a supplied mapping."""
    from codemind.core.context.mapping import map_error

    given = sum(x is not None for x in (text, node, mapping))
    if given != 1:
        raise SliceError("give exactly one of 'text', 'node' or 'mapping'")
    if mapping is None:
        try:
            mapping = map_error(index, text=text, node=node)
        except MappingError as exc:
            raise SliceError(str(exc)) from exc
    return build_slice(index, mapping, **budget)
