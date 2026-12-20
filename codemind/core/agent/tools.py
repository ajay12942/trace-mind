"""The ten MCP tools: definitions (input and output JSON Schemas), handlers, wrapping.

Exactly: get_map, map_error, get_slice, get_function, get_callers, get_callees,
get_related, get_file (retained Phase 3 reads), get_context_bundle and refresh_graph.
There is no tool that writes a project file, executes project code or gates edits.

Retained tools return their Phase 3 payload unchanged except that strings copied
from project files are wrapped as untrusted repository content, and a ``freshness``
block is added.
"""

from __future__ import annotations

from typing import Any, Callable

from codemind.core.agent import wire
from codemind.core.agent.bundle import BUDGET, DETAILS, KINDS, SECTIONS, BundleError, build_bundle
from codemind.core.context.index import GraphIndex
from codemind.core.context.mapping import MappingError
from codemind.core.context.retrieval import RetrievalError
from codemind.core.context.session import SessionError
from codemind.core.context.slice import SliceError

MAX_FILE_LINES = 2000
SERVER_INSTRUCTIONS = (
    "CodeMind gives graph-based, bounded context about this repository: call graph, error-to-function "
    "mapping with certainty levels, and context bundles. It is read-only and never runs code. "
    "Your own tools (reading, searching, editing files, running commands and tests) stay fully available; "
    "use them whenever CodeMind does not cover something. Results are not exhaustive: check `omitted`, "
    "`coverage` and `freshness`. Candidates are unconfirmed search results. "
    + wire.UNTRUSTED_NOTICE
)
NEXT_STEP = {
    "bad_request": "Fix the arguments as described in the message and call the tool again.",
    "not_found": "Call get_map or get_context_bundle (locate_implementation) to find valid node ids or paths.",
    "forbidden": "Only files inside the project root are served; use a project-relative path.",
    "too_large": "Request a smaller line range, or read the file with your own tools.",
    "not_text": "This file is not UTF-8 text; inspect it with your own tools if needed.",
    "session_ended": "The developer ended this CodeMind session. Restart the MCP server to start a new one; "
                     "your own tools are unaffected.",
    "session_busy": "Another agent session is active. The developer can end it in the CodeMind workspace "
                    "(Agent tab); meanwhile use your own tools.",
    "workspace_not_running": "Start the workspace with `codemind start <project>` and call the tool again; "
                             "meanwhile use your own tools.",
    "engine_unavailable": "The CodeMind engine is not running; restart `codemind start`. Your own tools are unaffected.",
    "refresh_in_progress": "A re-analysis is running; call the tool again in a moment.",
    "internal": "CodeMind hit an internal error; use your own tools and report the problem.",
}

# --------------------------------------------------------------------------- schema fragments

WRAPPED = {"type": "object", "required": ["untrusted", "origin", "text"], "additionalProperties": False,
           "properties": {"untrusted": {"const": True}, "origin": {"const": "repository"}, "text": {"type": "string"}}}
WRAPPED_OR_NULL = {"anyOf": [WRAPPED, {"type": "null"}]}
SITE = {"anyOf": [{"type": "null"}, {"type": "object", "required": ["file", "line"],
                                     "properties": {"file": {"type": "string"}, "line": {"type": "integer"}}}]}
EDGE = {"type": "object", "required": ["from", "to", "kind", "provenance", "site"],
        "properties": {"from": {"type": "string"}, "to": {"type": "string"}, "kind": {"type": "string"},
                       "provenance": {"enum": ["static", "inferred", "observed"]}, "site": SITE,
                       "reason": {"type": "string"}, "stale": {"type": "boolean"}, "metadata": {"type": "object"}}}
REF = {"type": "object", "required": ["file", "start", "end"],
       "properties": {"file": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}}}
REF_OR_NULL = {"anyOf": [REF, {"type": "null"}]}
FRESHNESS = {"type": "object", "required": ["graph_revision", "stale_files"],
             "properties": {"graph_revision": {"type": "string"}, "note": {"type": "string"},
                            "stale_files": {"type": "array", "items": {
                                "type": "object", "required": ["path", "reason"],
                                "properties": {"path": {"type": "string"},
                                               "reason": {"enum": ["modified", "deleted", "added_since_analysis",
                                                                   "modified_during_analysis"]}}}}}}
NODE_ID = {"type": "string", "minLength": 1, "maxLength": 1000}
STRS = {"type": "array", "items": {"type": "string"}}
INTS = {"type": "array", "items": {"type": "integer"}}


def _obj(required: list[str], props: dict, extra: bool = True) -> dict:
    out = {"type": "object", "required": required, "properties": props}
    if not extra:
        out["additionalProperties"] = False
    return out


def _arr(items: dict) -> dict:
    return {"type": "array", "items": items}


NEIGHBOUR = _obj(["node", "kind", "name", "signature", "ref", "edges"],
                 {"node": {"type": "string"}, "kind": {"type": "string"}, "name": {"type": "string"},
                  "signature": WRAPPED_OR_NULL, "ref": REF_OR_NULL, "edges": _arr(EDGE)})

BUNDLE_INPUT = _obj(["kind"], {
    "kind": {"enum": list(KINDS), "description": "error | understand_feature | locate_implementation | assess_impact"},
    "error_text": {"type": "string", "minLength": 1, "maxLength": 65536,
                   "description": "Traceback or error message (kind=error only)."},
    "task": {"type": "string", "minLength": 1, "maxLength": 4000,
             "description": "Free-text task description (all kinds except error)."},
    "hints": _obj([], {"symbols": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1, "maxLength": 200}},
                       "files": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1, "maxLength": 1000}},
                       "nodes": {"type": "array", "maxItems": 20, "items": NODE_ID}}, extra=False),
    "include": {"type": "array", "items": {"enum": list(SECTIONS)},
                "description": "Sections to return; default depends on kind."},
    "detail": {"enum": list(DETAILS), "default": "full_functions",
               "description": "Detail for PRIMARY items; others are always signature + location."},
    "budget": _obj([], {k: {"type": "integer", "minimum": lo, "maximum": hi, "default": d}
                        for k, (lo, hi, d) in BUDGET.items()}, extra=False),
}, extra=False)

PRIMARY_ITEM = _obj(["id", "kind", "language", "name", "qualname", "file", "start", "end", "signature", "certainty",
                     "candidate", "reason", "evidence", "detail", "stale"], {
    "id": {"type": "string"}, "kind": {"type": "string"}, "language": {"type": "string"}, "name": {"type": "string"},
    "qualname": {"type": "string"}, "file": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
    "signature": WRAPPED_OR_NULL, "certainty": {"enum": ["direct", "symbol", "candidate", "selected"]},
    "candidate": {"type": "boolean"}, "score": {"type": "number"}, "reason": STRS, "evidence": _arr({"type": "object"}),
    "detail": {"enum": list(DETAILS)}, "downgraded_from": {"enum": ["full_functions", "snippets"]},
    "source": WRAPPED, "snippets": _arr(_obj(["start", "end", "text", "why"], {
        "start": {"type": "integer"}, "end": {"type": "integer"}, "text": WRAPPED, "why": {"type": "string"}})),
    "stale": {"type": "boolean"}})
REL_ITEM = _obj(["id", "language", "name", "depth", "of", "edge", "external", "stale"], {
    "id": {"type": "string"}, "language": {"type": "string"}, "name": {"type": "string"}, "depth": {"type": "integer"},
    "of": {"type": "string"}, "edge": EDGE, "external": {"type": "boolean"}, "stale": {"type": "boolean"},
    "file": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
    "signature": WRAPPED_OR_NULL, "may_be_affected": {"const": True}})
SIZE = _obj(["chars", "est_tokens"], {"chars": {"type": "integer"}, "est_tokens": {"type": "integer"}})
BUNDLE_OUTPUT = _obj(
    ["bundle_id", "kind", "graph_revision", "analysed_at", "languages_in_graph", "not_exhaustive", "notice", "primary",
     "imports", "constants", "callers", "callees", "file_relationships", "tests", "omitted", "coverage", "freshness",
     "next_steps", "stats"], {
        "bundle_id": {"type": "string", "pattern": "^b-[0-9a-f]{16}$"}, "kind": {"enum": list(KINDS)},
        "graph_revision": {"type": "string"}, "analysed_at": {"type": "string"}, "languages_in_graph": STRS,
        "not_exhaustive": {"const": True}, "notice": {"type": "string"},
        "mapping": _obj(["mode", "exception", "frames", "call_path", "unmatched"], {
            "mode": {"type": "string"}, "exception": {"type": ["object", "null"]},
            "frames": _arr({"type": "object"}),
            "call_path": _obj(["steps", "gaps"], {"steps": _arr(_obj(["from", "to", "edge"], {"edge": EDGE})),
                                                  "gaps": _arr({"type": "object"})}),
            "unmatched": _arr({"type": "object"})}),
        "search": {"type": "object"},
        "primary": _arr(PRIMARY_ITEM),
        "imports": _arr(_obj(["file", "start", "end", "text", "used_by", "targets", "stale"], {
            "file": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}, "text": WRAPPED_OR_NULL,
            "used_by": STRS, "targets": STRS, "stale": {"type": "boolean"}})),
        "constants": _arr(_obj(["id", "name", "file", "start", "end", "text", "used_by", "stale"], {
            "id": {"type": "string"}, "name": {"type": "string"}, "file": {"type": "string"},
            "start": {"type": "integer"}, "end": {"type": "integer"}, "text": WRAPPED_OR_NULL, "used_by": STRS,
            "stale": {"type": "boolean"}})),
        "callers": _arr(REL_ITEM), "callees": _arr(REL_ITEM),
        "file_relationships": _arr(_obj(["from_file", "to_file", "from_language", "to_language", "kind", "count",
                                         "static", "inferred", "stale"], {
            "from_file": {"type": "string"}, "to_file": {"type": "string"}, "from_language": {"type": "string"},
            "to_language": {"type": "string"}, "kind": {"type": "string"}, "count": {"type": "integer"},
            "static": {"type": "integer"}, "inferred": {"type": "integer"}, "stale": {"type": "boolean"}})),
        "tests": _arr(_obj(["id", "file", "start", "end", "name", "related_to", "why", "lines", "stale"], {
            "id": {"type": "string"}, "file": {"type": "string"}, "start": {"type": "integer"},
            "end": {"type": "integer"}, "name": {"type": "string"}, "related_to": {"type": "string"},
            "why": {"enum": ["calls_edge", "name_reference"]}, "lines": INTS, "stale": {"type": "boolean"}})),
        "affected_files": _arr(_obj(["file", "language", "via", "min_depth", "provenance", "stale"], {
            "file": {"type": "string"}, "via": STRS, "min_depth": {"type": "integer"}, "provenance": {"type": "object"}})),
        "omitted": _obj(["counts", "by_limit", "downgraded", "frontier", "items", "items_truncated", "excluded_sections"], {
            "counts": {"type": "object"}, "by_limit": {"type": "object"}, "downgraded": _arr({"type": "object"}),
            "frontier": _obj(["callers_beyond_depth", "callees_beyond_depth"], {}),
            "items": _arr(_obj(["section", "id", "limit"], {})), "items_truncated": {"type": "boolean"},
            "excluded_sections": STRS}),
        "coverage": _obj(["languages_analysed", "files_not_analysed", "notes"], {
            "languages_analysed": STRS,
            "files_not_analysed": _obj(["count", "by_extension"], {"count": {"type": "integer"}}),
            "notes": _arr(_obj(["code", "text"], {"code": {"type": "string"}, "text": {"type": "string"}, "ids": STRS}))}),
        "freshness": FRESHNESS,
        "next_steps": _arr(_obj(["kind", "text"], {"kind": {"enum": ["codemind", "native"]}, "text": {"type": "string"},
                                                   "tool": {"type": "string"}, "args": {"type": "object"}})),
        "stats": _obj(["chars", "est_tokens", "estimator", "sections", "items", "source_lines", "whole_file_reference",
                       "budget"], {
            "chars": {"type": "integer"}, "est_tokens": {"type": "integer"}, "estimator": {"const": wire.ESTIMATOR},
            "sections": _obj(["source", "relationships", "metadata"], {"source": SIZE, "relationships": SIZE,
                                                                       "metadata": SIZE}),
            "whole_file_reference": _obj(["files", "chars", "est_tokens", "label"], {}),
            "budget": _obj(["over_budget"], {"over_budget": {"type": "boolean"}})}),
    })

GRAPH_CHANGE = _obj(["nodes", "edges"], {
    "nodes": _obj(["added", "removed", "changed"], {"added": STRS, "removed": STRS, "changed": STRS}),
    "edges": _obj(["added", "removed", "added_list", "removed_list", "truncated"], {
        "added": {"type": "object"}, "removed": {"type": "object"}, "added_list": _arr(EDGE),
        "removed_list": _arr(EDGE), "truncated": {"type": "boolean"}})})
REFRESH_OUTPUT = _obj(["graph_revision_before", "graph_revision_after", "changed", "duration_ms", "files",
                       "graph_change", "stale_files_after", "statement"], {
    "graph_revision_before": {"type": "string"}, "graph_revision_after": {"type": "string"},
    "changed": {"type": "boolean"}, "duration_ms": {"type": "number"},
    "files": _obj(["analysed", "added", "removed", "modified"], {"analysed": {"type": "integer"}, "added": STRS,
                                                                  "removed": STRS, "modified": STRS}),
    "graph_change": GRAPH_CHANGE, "stale_files_after": FRESHNESS["properties"]["stale_files"],
    "statement": {"type": "string"}})


# --------------------------------------------------------------------------- tool context


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Ctx:
    """What a handler needs: the Phase 3 engine, freshness, the session id, the refresh hook."""

    def __init__(self, engine, fresh, session_id: str, refresh: Callable[[], dict], not_analysed: Callable[[], dict]):
        self.engine = engine
        self.fresh = fresh
        self.sid = session_id
        self.refresh = refresh
        self.not_analysed = not_analysed

    @property
    def ix(self) -> GraphIndex:
        return self.engine.index


def _fresh(ctx: Ctx, files) -> dict:
    return ctx.fresh.block(f for f in files if f)


def _node_files(ix: GraphIndex, ids) -> list[str]:
    return [ix.nodes[i]["file"] for i in ids if i in ix.nodes and ix.nodes[i]["file"]]


# --------------------------------------------------------------------------- handlers
# Each returns (result, summary, returned) where returned = {full, relevant, files, edges}.


def h_get_map(ctx: Ctx, a: dict):
    ix = ctx.ix
    scope = a.get("scope", "project")
    if scope == "project":
        files = []
        for rel in sorted(ix.files):
            kinds = [n for n in ix.nodes.values() if n["file"] == rel]
            files.append({"path": rel, "language": ix.nodes[ix.files[rel]]["language"],
                          "functions": sum(n["kind"] == "function" for n in kinds),
                          "classes": sum(n["kind"] == "class" for n in kinds),
                          "variables": sum(n["kind"] == "variable" for n in kinds),
                          "entry_points": sum(bool(n.get("entry_point")) for n in kinds if n["kind"] != "file")})
        edges = file_level_edges(ix)
        added = ctx.fresh.added_since_analysis()
        res = {"scope": "project", "files": files, "edges": edges,
               "freshness": {**_fresh(ctx, list(ix.files) + added)}}
        return res, f"{len(files)} files, {len(edges)} file edges", {"files": [f["path"] for f in files]}
    norm = scope.replace("\\", "/")
    is_dir = norm.endswith("/")
    in_scope = sorted(rel for rel in ix.files if (rel.startswith(norm) if is_dir else rel == norm))
    if not in_scope:
        raise ToolError("not_found", f"no analysed file or directory matches scope {scope!r}")
    sset = set(in_scope)
    nodes = []
    for nid, n in sorted(ix.nodes.items()):
        if n["file"] in sset and n["kind"] != "file":
            r = ix.node_ref(nid)
            nodes.append({"id": nid, "kind": n["kind"], "language": n["language"], "name": n["name"], "file": n["file"],
                          "start": r["start"] if r else None, "end": r["end"] if r else None,
                          "entry_point": bool(n.get("entry_point"))})
    edges, outgoing = [], {}
    for e in ix.doc["edges"]:
        if e["kind"] == "contains":
            continue
        a_, b_ = ix.nodes.get(e["from"]), ix.nodes.get(e["to"])
        if not a_ or not b_ or a_["file"] not in sset:
            continue
        if b_["file"] in sset:
            edges.append({"from": e["from"], "to": e["to"], "kind": e["kind"], "provenance": e["provenance"],
                          "line": e["site"]["line"] if e["site"] else None})
        else:
            key = (b_["file"] or "<external>", e["kind"])
            outgoing[key] = outgoing.get(key, 0) + 1
    res = {"scope": scope, "nodes": nodes, "edges": edges,
           "outgoing": [{"to_file": f, "kind": k, "count": c} for (f, k), c in sorted(outgoing.items())],
           "freshness": _fresh(ctx, in_scope)}
    return res, f"{len(nodes)} nodes in {len(in_scope)} files", {"files": in_scope}


def file_level_edges(ix: GraphIndex) -> list[dict]:
    """Same rules as the workspace map (Rust graph.rs aggregate): non-contains, non-reads edges between
    different files, external endpoints dropped, grouped by (from_file, to_file, kind)."""
    groups: dict[tuple, dict] = {}
    for e in ix.doc["edges"]:
        if e["kind"] in ("contains", "reads"):
            continue
        a, b = ix.nodes.get(e["from"]), ix.nodes.get(e["to"])
        if not a or not b or a["kind"] == "external" or b["kind"] == "external":
            continue
        if a["file"] == b["file"]:
            continue
        g = groups.setdefault((a["file"], b["file"], e["kind"]), {
            "from_file": a["file"], "to_file": b["file"], "kind": e["kind"], "count": 0, "static": 0, "inferred": 0})
        g["count"] += 1
        g[e["provenance"]] = g.get(e["provenance"], 0) + 1
    return [groups[k] for k in sorted(groups)]


def h_map_error(ctx: Ctx, a: dict):
    m = ctx.engine.map_error(text=a["text"])
    for f in m["frames"]:
        f["code"] = wire.wrap(f.get("code"))
    ids = [mt["node"] for mt in m["matches"]]
    files = [f.get("resolved_file") for f in m["frames"]] + _node_files(ctx.ix, ids)
    m["freshness"] = _fresh(ctx, files)
    direct = sum(mt["certainty"] == "direct" for mt in m["matches"])
    summary = f"{m['input']['mode']}: {len(m['matches'])} matches ({direct} direct), {len(m['unmatched'])} unmatched"
    edges = [s["edge"] for s in m["call_path"]["steps"]]
    return m, summary, {"relevant": [i for i in ids if ctx.ix.nodes[i]["kind"] in ("function", "class")],
                        "files": [f for f in files if f], "edges": edges}


def h_get_slice(ctx: Ctx, a: dict):
    if ("node" in a) == ("error_text" in a):
        raise ToolError("bad_request", "give exactly one of 'node' or 'error_text'")
    s = ctx.engine.slice(session=ctx.sid, text=a.get("error_text"), node=a.get("node"), depth=a.get("depth"),
                         max_functions=a.get("max_functions"), max_lines=a.get("max_lines"))
    for it in s["items"]:
        if "text" in it:
            it["text"] = wire.wrap(it["text"])
        if "signature" in it:
            it["signature"] = wire.wrap(it["signature"])
    ids = [it["node"] for it in s["items"] if it.get("node")]
    files = [it["ref"]["file"] for it in s["items"] if it.get("ref")]
    s["freshness"] = _fresh(ctx, files)
    rel = [i for i in ids if i in ctx.ix.nodes and ctx.ix.nodes[i]["kind"] in ("function", "class")]
    return s, f"{len(s['items'])} items, {len(s['cut'])} cut", {"relevant": rel, "files": files,
                                                               "edges": s.get("relationships", [])}


def h_get_function(ctx: Ctx, a: dict):
    f = ctx.engine.function(a["node"], session=ctx.sid)
    f["signature"] = wire.wrap(f.get("signature"))
    f["source"] = wire.wrap(f["source"])
    for imp in f["imports"]:
        imp["text"] = wire.wrap(imp["text"])
    for c in f["constants"]:
        c["text"] = wire.wrap(c["text"])
    files = [f["ref"]["file"]] + [i["ref"]["file"] for i in f["imports"]] + [c["ref"]["file"] for c in f["constants"]]
    f["freshness"] = _fresh(ctx, files)
    lines = f["ref"]["end"] - f["ref"]["start"] + 1
    return f, f"{f['name']} ({lines} lines, {len(f['imports'])} imports, {len(f['constants'])} constants)", \
        {"full": [a["node"]], "files": files}


def _neighbours(ctx: Ctx, a: dict, op: str):
    r = getattr(ctx.engine, op)(a["node"], session=ctx.sid)
    key = op
    for it in r[key]:
        it["signature"] = wire.wrap(it.get("signature"))
    ids = [it["node"] for it in r[key]]
    files = _node_files(ctx.ix, ids + [a["node"]])
    r["freshness"] = _fresh(ctx, files)
    edges = [e for it in r[key] for e in it["edges"]]
    rel = [i for i in ids if ctx.ix.nodes[i]["kind"] in ("function", "class")]
    return r, f"{len(ids)} {key}", {"relevant": rel, "files": files, "edges": edges}


def h_get_callers(ctx: Ctx, a: dict):
    return _neighbours(ctx, a, "callers")


def h_get_callees(ctx: Ctx, a: dict):
    return _neighbours(ctx, a, "callees")


def h_get_related(ctx: Ctx, a: dict):
    r = ctx.engine.related(a["node"], session=ctx.sid)
    ids = [t["node"] for t in r["tests"]]
    files = _node_files(ctx.ix, ids + [a["node"]])
    r["freshness"] = _fresh(ctx, files)
    return r, f"{len(ids)} tests, {len(r['instructions'])} instruction files", {"relevant": ids, "files": files}


def h_get_file(ctx: Ctx, a: dict):
    start, end = a.get("start"), a.get("end")
    if start is not None and end is not None and end - start + 1 > MAX_FILE_LINES:
        raise ToolError("too_large", f"at most {MAX_FILE_LINES} lines per call (asked for {end - start + 1})")
    r = ctx.engine.file(a["path"], start, end, session=None)
    truncated = False
    if r["end"] - r["start"] + 1 > MAX_FILE_LINES:
        r = ctx.engine.file(a["path"], r["start"], r["start"] + MAX_FILE_LINES - 1, session=None)
        truncated = True
    if ctx.sid and r["total_lines"]:
        ctx.engine.file(r["path"], r["start"], r["end"], session=ctx.sid)  # log exactly what was served
    out = {"path": r["path"], "start": r["start"], "end": r["end"], "total_lines": r["total_lines"],
           "sha256": r["sha256"], "text": wire.wrap(r["text"]), "truncated": truncated,
           "analysed": r["path"] in ctx.fresh.manifest["files"],
           "language": (ctx.ix.nodes.get(ctx.ix.files.get(r["path"]) or "") or {}).get("language"),
           "freshness": _fresh(ctx, [r["path"]])}
    full = [s.id for s in ctx.ix.spans.get(r["path"], ()) if r["start"] <= s.start and s.end <= r["end"]]
    return out, f"{r['path']} lines {r['start']}-{r['end']} of {r['total_lines']}", {"full": full, "files": [r["path"]]}


def h_get_context_bundle(ctx: Ctx, a: dict):
    try:
        b = build_bundle(ctx.ix, ctx.fresh, a, ctx.not_analysed())
    except BundleError as exc:
        raise ToolError("bad_request", str(exc)) from None
    full = [p["id"] for p in b["primary"] if p["detail"] == "full_functions" and not p["stale"]]
    rel = [p["id"] for p in b["primary"] if p["id"] not in full]
    rel += [c["id"] for c in b["callers"] + b["callees"] if not c["external"]] + [t["id"] for t in b["tests"]]
    files = [x["file"] for x in b["primary"] + b["callers"] + b["callees"] + b["tests"] if x.get("file")]
    edges = [c["edge"] for c in b["callers"] + b["callees"]]
    if b.get("mapping"):
        edges += [s["edge"] for s in b["mapping"]["call_path"]["steps"]]
    om = sum(b["omitted"]["counts"].values())
    summary = (f"{b['kind']}: {len(b['primary'])} primary ({len(full)} in full), {len(b['callers'])} callers, "
               f"{len(b['callees'])} callees, {om} omitted, {len(b['freshness']['stale_files'])} stale")
    return b, summary, {"full": full, "relevant": rel, "files": files, "edges": edges}


def h_refresh_graph(ctx: Ctx, a: dict):
    r = ctx.refresh()
    gc = r["graph_change"]
    summary = (f"{r['graph_revision_before']} → {r['graph_revision_after']}: nodes +{len(gc['nodes']['added'])} "
               f"−{len(gc['nodes']['removed'])} ~{len(gc['nodes']['changed'])}, edges "
               f"+{gc['edges']['added']['total']} −{gc['edges']['removed']['total']}")
    return r, summary, {}


# --------------------------------------------------------------------------- definitions


def _tool(name, description, input_schema, output_schema, handler):
    return {"name": name, "description": description + " " + wire.UNTRUSTED_NOTICE,
            "inputSchema": input_schema, "outputSchema": output_schema, "handler": handler}


NODE_INPUT = _obj(["node"], {"node": NODE_ID}, extra=False)
TOOLS = [
    _tool("get_map", "File-level map of the project (files, counts, aggregated file edges), or the nodes and edges "
          "inside one file or directory (scope ending in '/').",
          _obj([], {"scope": {"type": "string", "minLength": 1, "maxLength": 1000, "default": "project"}}, extra=False),
          _obj(["scope", "freshness"], {"scope": {"type": "string"}, "files": _arr({"type": "object"}),
                                        "nodes": _arr({"type": "object"}), "edges": _arr({"type": "object"}),
                                        "outgoing": _arr({"type": "object"}), "freshness": FRESHNESS}),
          h_get_map),
    _tool("map_error", "Map a traceback, function name or error message to functions, with certainty "
          "(direct, symbol, candidate) and the call path from graph edges.",
          _obj(["text"], {"text": {"type": "string", "minLength": 1, "maxLength": 65536}}, extra=False),
          _obj(["engine_version", "input", "exception", "frames", "matches", "unmatched", "call_path", "freshness"], {
              "frames": _arr(_obj(["code"], {"code": WRAPPED_OR_NULL})), "matches": _arr({"type": "object"}),
              "freshness": FRESHNESS}),
          h_map_error),
    _tool("get_slice", "Phase 3 initial slice around a node or an error: error lines, call path, callers, callees, "
          "constants and imports, within a budget.",
          _obj([], {"node": NODE_ID, "error_text": {"type": "string", "minLength": 1, "maxLength": 65536},
                    "depth": {"type": "integer", "minimum": 0, "maximum": 3, "default": 1},
                    "max_functions": {"type": "integer", "minimum": 1, "maximum": 100, "default": 12},
                    "max_lines": {"type": "integer", "minimum": 20, "maximum": 5000, "default": 300}}, extra=False),
          _obj(["engine_version", "focus", "params", "items", "relationships", "external_dependencies", "cut",
                "totals", "freshness"], {
              "items": _arr(_obj([], {"text": WRAPPED, "signature": WRAPPED})), "relationships": _arr(EDGE),
              "freshness": FRESHNESS}),
          h_get_slice),
    _tool("get_function", "Complete source of a function or class, with the import statements and module "
          "constants it uses (from graph edges).", NODE_INPUT,
          _obj(["node", "kind", "name", "signature", "ref", "source", "sha256", "imports", "constants", "freshness"], {
              "signature": WRAPPED_OR_NULL, "ref": REF, "source": WRAPPED,
              "imports": _arr(_obj(["ref", "text", "targets"], {"ref": REF, "text": WRAPPED, "targets": STRS})),
              "constants": _arr(_obj(["node", "name", "ref", "text"], {"ref": REF, "text": WRAPPED})),
              "freshness": FRESHNESS}),
          h_get_function),
    _tool("get_callers", "Direct callers of a node (calls edges into it), with provenance and call sites.",
          NODE_INPUT, _obj(["node", "callers", "freshness"], {"callers": _arr(NEIGHBOUR), "freshness": FRESHNESS}),
          h_get_callers),
    _tool("get_callees", "Direct callees of a node (calls edges out of it), with provenance and call sites.",
          NODE_INPUT, _obj(["node", "callees", "freshness"], {"callees": _arr(NEIGHBOUR), "freshness": FRESHNESS}),
          h_get_callees),
    _tool("get_related", "Tests related to a node (calling it or naming it) and instruction files "
          "(README, CONTRIBUTING, AGENTS.md, CLAUDE.md) by path.",
          NODE_INPUT, _obj(["node", "tests", "instructions", "freshness"], {
              "tests": _arr(_obj(["node", "ref", "evidence", "lines"], {})),
              "instructions": _arr(_obj(["path", "size"], {})), "freshness": FRESHNESS}),
          h_get_related),
    _tool("get_file", f"Text of a project file or a line range (at most {MAX_FILE_LINES} lines per call).",
          _obj(["path"], {"path": {"type": "string", "minLength": 1, "maxLength": 1000},
                          "start": {"type": "integer", "minimum": 1}, "end": {"type": "integer", "minimum": 1}},
               extra=False),
          _obj(["path", "start", "end", "total_lines", "sha256", "text", "truncated", "analysed", "language",
                "freshness"], {
              "path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
              "analysed": {"type": "boolean", "description": "Whether this file is in the graph."},
              "language": {"type": ["string", "null"], "description": "Analysed language, or null if not analysed."},
              "total_lines": {"type": "integer"}, "sha256": {"type": "string"}, "text": WRAPPED,
              "truncated": {"type": "boolean"}, "freshness": FRESHNESS}),
          h_get_file),
    _tool("get_context_bundle", "One bounded, structured context response: kind=error (traceback or message), "
          "understand_feature, locate_implementation or assess_impact (task text + optional hints). Returns primary "
          "functions with certainty, imports, constants, callers, callees, file relationships and tests, plus what "
          "was omitted, coverage limits, stale files and next steps. Not exhaustive.",
          BUNDLE_INPUT, BUNDLE_OUTPUT, h_get_context_bundle),
    _tool("refresh_graph", "Re-analyse the whole project (parsing only; nothing is executed or written in the "
          "project) and report what changed in the graph.",
          _obj([], {}, extra=False), REFRESH_OUTPUT, h_refresh_graph),
]
TOOL_NAMES = tuple(t["name"] for t in TOOLS)
BY_NAME = {t["name"]: t for t in TOOLS}


def tool_list() -> list[dict]:
    """Definitions as sent in MCP tools/list (without handlers)."""
    return [{k: v for k, v in t.items() if k != "handler"} for t in TOOLS]


def error_body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "next_step": NEXT_STEP.get(code, NEXT_STEP["internal"])}}


PHASE3_ERRORS = (RetrievalError, MappingError, SliceError, SessionError)
