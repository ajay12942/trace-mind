"""get_context_bundle: one bounded, deterministic context response. Language-neutral.

Kinds:
  error                  Phase 3 mapping (direct / symbol / candidate) and its call path
  understand_feature     deterministic task search (candidates) + neighbourhood
  locate_implementation  deterministic task search, fewer primaries
  assess_impact          given or located functions, transitive callers (may be affected)

Every item is a graph node or edge, or text read from a project file at a graph
range. Nothing is invented; candidates stay labelled candidates. Budgets are applied
in a fixed priority order and everything cut is reported in ``omitted``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from codemind.core.agent import wire
from codemind.core.agent.freshness import Freshness, files_not_analysed
from codemind.core.agent.search import resolve_hints, search
from codemind.core.context.index import GraphIndex, edge_view
from codemind.core.context.mapping import MappingError, map_error
from codemind.core.context.retrieval import RetrievalError, related_tests, requirements

KINDS = ("error", "understand_feature", "locate_implementation", "assess_impact")
SECTIONS = ("functions", "source", "imports", "constants", "callers", "callees", "file_relationships", "tests")
DETAILS = ("signatures", "snippets", "full_functions")
DEFAULT_INCLUDE = {
    "error": SECTIONS,
    "understand_feature": ("functions", "source", "imports", "constants", "callers", "callees", "file_relationships"),
    "locate_implementation": ("functions", "source", "callers"),
    "assess_impact": ("functions", "callers", "file_relationships", "tests"),
}
BUDGET = {  # name: (min, max, default)
    "max_functions": (1, 200, 20),
    "max_source_lines": (0, 5000, 300),
    "max_tokens": (2000, 50000, 6000),
    "caller_depth": (0, 5, 1),
    "callee_depth": (0, 3, 1),
}
KIND_BUDGET_DEFAULTS = {"assess_impact": {"caller_depth": 2, "callee_depth": 0}}
PRIMARY_LIMIT = {"error": 5, "understand_feature": 5, "locate_implementation": 3, "assess_impact": 3}
SNIPPET_CONTEXT = 3
MAX_HINTS = 20
MAX_OMITTED_ITEMS = 200  # recorded; how many are sent is st["items_cap"]
OMITTED_ITEMS_SENT = 20
OMITTED_ITEMS_MIN = 5
FILE_EDGE_KINDS = ("calls", "imports")  # same as the map's file-level aggregation
DYNAMIC_REASONS = {"dispatch_table", "dynamic_callee", "unknown_receiver", "overridable_method"}
UNRESOLVED_REASONS = {"unresolved_import", "star_import"}

NOTICE = ("This bundle is a bounded selection from the code graph. It is not exhaustive. "
          "What it omits or cannot know is listed in omitted and coverage; "
          "you can read and search the repository directly at any time.")
COVERAGE_TEXT = {
    "not_exhaustive": "Bounded selection; the repository may contain more relevant code.",
    "no_primary": "Nothing in the graph matched this request.",
    "candidates_not_confirmed": "Candidates come from a text search and are not confirmed.",
    "inferred_edges": "Some returned edges are inferred (heuristic), not confirmed from code.",
    "dynamic_dispatch": "Dynamic dispatch: some call targets are guessed or unknown.",
    "reflection": "Reflection: some call targets cannot be known statically.",
    "unresolved_imports": "Some imports in these files could not be resolved.",
    "external_calls_not_followed": "Calls into external packages are listed, not followed.",
    "files_not_analysed": "Some project files are not analysed by any adapter.",
    "cross_language_not_in_graph": ("The graph records no relationships between languages (for example "
                                    "templates, HTTP routes, frontend calls to backend endpoints); none are shown."),
    "call_path_gap": "The call path has gaps where the graph has no edge.",
    "depth_limit": "Callers or callees continue beyond the requested depth.",
    "stale_files": "Some files changed since analysis; their graph facts may be out of date.",
}


class BundleError(ValueError):
    """Bad input; message says what to fix."""


# --------------------------------------------------------------------------- input


def _int_in(v: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise BundleError(f"budget.{name} must be an integer {lo}..{hi}")
    return v


def _str_list(v: Any, name: str, max_len: int) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > MAX_HINTS or not all(isinstance(s, str) and 1 <= len(s) <= max_len for s in v):
        raise BundleError(f"hints.{name} must be a list of at most {MAX_HINTS} strings of 1..{max_len} characters")
    return sorted(set(v))


def normalise(args: dict) -> dict:
    """Validate and fill defaults. The result is canonical (used for the bundle id)."""
    if not isinstance(args, dict):
        raise BundleError("arguments must be an object")
    known = {"kind", "error_text", "task", "hints", "include", "detail", "budget"}
    extra = sorted(set(args) - known)
    if extra:
        raise BundleError(f"unknown argument(s): {', '.join(extra)}")
    kind = args.get("kind")
    if kind not in KINDS:
        raise BundleError(f"kind must be one of {', '.join(KINDS)}")
    q: dict[str, Any] = {"kind": kind}
    if kind == "error":
        t = args.get("error_text")
        if not isinstance(t, str) or not t.strip() or len(t) > 65536:
            raise BundleError("kind=error needs error_text (1..65536 characters)")
        if args.get("task") is not None:
            raise BundleError("task is only for understand_feature, locate_implementation and assess_impact")
        q["error_text"] = t
    else:
        t = args.get("task")
        if not isinstance(t, str) or not t.strip() or len(t) > 4000:
            raise BundleError(f"kind={kind} needs task (1..4000 characters)")
        if args.get("error_text") is not None:
            raise BundleError("error_text is only for kind=error")
        q["task"] = t
    hints = args.get("hints") or {}
    if not isinstance(hints, dict) or set(hints) - {"symbols", "files", "nodes"}:
        raise BundleError("hints may only contain symbols, files, nodes")
    q["hints"] = {"symbols": _str_list(hints.get("symbols"), "symbols", 200),
                  "files": _str_list(hints.get("files"), "files", 1000),
                  "nodes": _str_list(hints.get("nodes"), "nodes", 1000)}
    inc = args.get("include")
    if inc is None:
        inc = list(DEFAULT_INCLUDE[kind])
    if not isinstance(inc, list) or not all(s in SECTIONS for s in inc):
        raise BundleError(f"include must be a list of: {', '.join(SECTIONS)}")
    q["include"] = [s for s in SECTIONS if s in set(inc) | {"functions"}]
    detail = args.get("detail", "full_functions")
    if detail not in DETAILS:
        raise BundleError(f"detail must be one of {', '.join(DETAILS)}")
    q["detail"] = detail
    b = args.get("budget") or {}
    if not isinstance(b, dict) or set(b) - set(BUDGET):
        raise BundleError(f"budget may only contain {', '.join(BUDGET)}")
    defaults = {k: v[2] for k, v in BUDGET.items()} | KIND_BUDGET_DEFAULTS.get(kind, {})
    q["budget"] = {k: _int_in(b.get(k, defaults[k]), k, *BUDGET[k][:2]) for k in BUDGET}
    return q


# --------------------------------------------------------------------------- working state


@dataclass
class Primary:
    id: str
    certainty: str
    reason: list[str]
    evidence: list[dict]
    score: float | None = None
    focus_lines: list[int] = field(default_factory=list)
    detail: str = "signatures"
    downgraded_from: str | None = None


@dataclass
class Rel:  # a caller or callee
    id: str
    depth: int
    of: str
    edge: dict
    external: bool = False


def _edge(e: dict) -> dict:
    v = edge_view(e)
    out = {"from": v["from"], "to": v["to"], "kind": v["kind"], "provenance": v["provenance"], "site": v["site"]}
    reason = (v.get("metadata") or {}).get("reason")
    if reason:
        out["reason"] = reason
    return out


class _Builder:
    def __init__(self, index: GraphIndex, fresh: Freshness, q: dict):
        self.ix = index
        self.fresh = fresh
        self.q = q
        self.inc = set(q["include"])
        self.budget = q["budget"]
        self.omitted_items: list[dict] = []
        self.by_limit = {k: 0 for k in ("max_functions", "max_source_lines", "max_tokens", "caller_depth",
                                        "callee_depth", "primary_limit")}
        self.counts = {s: 0 for s in ("primary", "callers", "callees", "imports", "constants", "tests",
                                      "file_relationships")}
        self.downgraded: list[dict] = []
        self.mapping: dict | None = None
        self.search_info: dict | None = None
        self.primaries: list[Primary] = []

    # -- helpers

    def omit(self, section: str, key: str, limit: str, n: int = 1) -> None:
        self.counts[section] += n
        self.by_limit[limit] += n
        if len(self.omitted_items) < MAX_OMITTED_ITEMS:
            self.omitted_items.append({"section": section, "id": key, "limit": limit})
        else:
            self._items_truncated = True

    def file_of(self, nid: str) -> str | None:
        n = self.ix.nodes.get(nid)
        return n["file"] if n else None

    def lines(self, rel: str, start: int, end: int) -> str | None:
        ls = self.ix.read_lines(rel)
        if ls is None:
            return None
        return "\n".join(ls[start - 1:end])

    # -- 1. primaries

    def choose_primaries(self) -> None:
        q, ix = self.q, self.ix
        resolved, unresolved = resolve_hints(ix, q["hints"])
        limit = PRIMARY_LIMIT[q["kind"]]
        seen: set[str] = set()

        def add(p: Primary) -> None:
            if p.id not in seen and ix.nodes[p.id]["kind"] in ("function", "class"):
                seen.add(p.id)
                self.primaries.append(p)

        if q["kind"] == "error":
            try:
                m = map_error(ix, text=q["error_text"])
            except MappingError as exc:
                raise BundleError(str(exc)) from None
            self.mapping = m
            direct_frames = sorted((f for f in m["frames"] if f["certainty"] == "direct"), key=lambda f: -f["index"])
            for f in direct_frames:
                for nid in f["matches"]:
                    if nid in seen:
                        next(p for p in self.primaries if p.id == nid).focus_lines.append(f["line"])
                        continue
                    add(Primary(nid, "direct", [f"frame {f['index']}"],
                                [{"type": "frame", "frame": f["index"], "file": f["resolved_file"], "line": f["line"]}],
                                focus_lines=[f["line"]]))
            cands = 0
            for mt in m["matches"]:
                if mt["node"] in seen:
                    continue
                if mt["certainty"] == "candidate":
                    if cands >= limit:
                        self.omit("primary", mt["node"], "primary_limit")
                        continue
                    cands += 1
                lines = [h["line"] for ev in mt["evidence"] for h in ev.get("hits", []) if "line" in h]
                add(Primary(mt["node"], mt["certainty"], [mt["certainty"]], mt["evidence"], mt["score"],
                            focus_lines=sorted(set(lines))))
            for nid in resolved["nodes"]:
                add(Primary(nid, "selected", ["hint_node"], [{"type": "hint", "node": nid}]))
            self.search_info = {"hints_used": resolved, "hints_unresolved": unresolved} if any(q["hints"].values()) else None
            return

        for nid in resolved["nodes"]:
            add(Primary(nid, "selected", ["hint_node"], [{"type": "hint", "node": nid}]))
        terms: list[str] = []
        if q["kind"] == "assess_impact" and (resolved["nodes"] or resolved["symbols"]):
            for sym, ids in sorted(resolved["symbols"].items()):
                for nid in ids:
                    add(Primary(nid, "symbol", ["hint_symbol"], [{"type": "hint", "symbol": sym}]))
        else:
            res = search(ix, q["task"], resolved)
            terms = res["terms"]
            taken = 0
            for r in res["ranked"]:
                if r["node"] in seen:
                    continue
                if taken >= limit:
                    self.omit("primary", r["node"], "primary_limit")
                    continue
                taken += 1
                hits = r["evidence"][0]["hits"]
                add(Primary(r["node"], "candidate", sorted({h["kind"] for h in hits}), r["evidence"], r["score"],
                            focus_lines=sorted({h["line"] for h in hits if "line" in h})))
        self.search_info = {"terms": terms, "hints_used": resolved, "hints_unresolved": unresolved}

    # -- 2. neighbourhood (full lists, before budgets)

    def walk(self, direction: str, depth: int) -> tuple[list[Rel], int]:
        """Breadth-first over calls edges. Returns (items, nodes beyond depth)."""
        start = [p.id for p in self.primaries]
        seen = set(start)
        items: list[Rel] = []
        frontier = start
        for d in range(1, depth + 1):
            found: dict[str, Rel] = {}
            for of in frontier:
                edges = self.ix.edges_in(of, "calls") if direction == "in" else self.ix.edges_out(of, "calls")
                for e in edges:
                    other = e["from"] if direction == "in" else e["to"]
                    if other in seen:
                        continue
                    cand = Rel(other, d, of, _edge(e), self.ix.nodes[other]["kind"] == "external")
                    old = found.get(other)
                    if old is None or (e["provenance"] == "static" and old.edge["provenance"] != "static"):
                        found[other] = cand
            level = sorted(found.values(), key=lambda r: (r.edge["provenance"] != "static", r.id))
            items += level
            seen.update(found)
            frontier = [r.id for r in level if not r.external]
        beyond: set[str] = set()
        for of in frontier:
            edges = self.ix.edges_in(of, "calls") if direction == "in" else self.ix.edges_out(of, "calls")
            for e in edges:
                other = e["from"] if direction == "in" else e["to"]
                if other not in seen:
                    beyond.add(other)
        return items, len(beyond)

    # -- 3. assemble everything


def _snippet_ranges(focus: list[int], start: int, end: int) -> list[tuple[int, int]]:
    if not focus:
        return [(start, min(end, start + 4))]
    rs = sorted((max(start, ln - SNIPPET_CONTEXT), min(end, ln + SNIPPET_CONTEXT)) for ln in focus if start <= ln <= end)
    if not rs:
        return [(start, min(end, start + 4))]
    merged = [rs[0]]
    for a, b in rs[1:]:
        if a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def build_bundle(index: GraphIndex, fresh: Freshness, args: dict, not_analysed: dict | None = None) -> dict:
    q = normalise(args)
    B = _Builder(index, fresh, q)
    B._items_truncated = False
    B.choose_primaries()
    ix, budget, inc = index, q["budget"], B.inc

    callers_all, callers_beyond = B.walk("in", budget["caller_depth"]) if "callers" in inc else ([], 0)
    callees_all, callees_beyond = B.walk("out", budget["callee_depth"]) if "callees" in inc else ([], 0)

    # Imports / constants of the primaries (reads edges, Phase 3 requirements).
    imports_all: dict[tuple[str, int], dict] = {}
    consts_all: dict[str, dict] = {}
    if inc & {"imports", "constants"}:
        for p in B.primaries:
            try:
                req = requirements(ix, p.id)
            except RetrievalError:
                continue
            if "imports" in inc:
                for imp in req["imports"]:
                    r = imp["ref"]
                    e = imports_all.setdefault((r["file"], r["start"]), {"ref": r, "targets": set(), "used_by": set()})
                    e["targets"].update(imp["targets"])
                    e["used_by"].update(imp["used_by"])
            if "constants" in inc:
                for c in req["constants"]:
                    e = consts_all.setdefault(c["node"], {"node": c["node"], "name": c["name"], "ref": c["ref"],
                                                          "used_by": set()})
                    e["used_by"].update(c["used_by"])
    imports_list = [imports_all[k] for k in sorted(imports_all)]
    consts_list = sorted(consts_all.values(), key=lambda c: (c["ref"]["file"], c["ref"]["start"], c["node"]))

    tests_all: list[dict] = []
    if "tests" in inc:
        seen_t: set[str] = set()
        for p in B.primaries:
            for t in related_tests(ix, p.id):
                if t["node"] not in seen_t:
                    seen_t.add(t["node"])
                    tests_all.append({**t, "related_to": p.id})
        tests_all.sort(key=lambda t: t["node"])

    # Stale files among everything that could be returned.
    files = {B.file_of(p.id) for p in B.primaries} | {B.file_of(r.id) for r in callers_all + callees_all}
    files |= {i["ref"]["file"] for i in imports_list} | {c["ref"]["file"] for c in consts_list}
    files |= {t["ref"]["file"] for t in tests_all if t["ref"]}
    stale = fresh.stale_set(f for f in files if f)

    # ---- budget pass A: functions and source lines, in priority order
    used_fn = 0
    used_lines = 0
    want_source = "source" in inc
    kept_primary: list[Primary] = []
    for p in B.primaries:
        if used_fn + 1 > budget["max_functions"]:
            B.omit("primary", p.id, "max_functions")
            continue
        used_fn += 1
        kept_primary.append(p)
        f = B.file_of(p.id)
        if not want_source or f in stale:
            p.detail = "signatures"
            continue
        r = ix.node_ref(p.id)
        want = q["detail"]
        for level in DETAILS[DETAILS.index(want)::-1]:  # requested, then cheaper
            if level == "signatures":
                cost = 0
            elif level == "full_functions":
                cost = r["end"] - r["start"] + 1
            else:
                cost = sum(b - a + 1 for a, b in _snippet_ranges(p.focus_lines, r["start"], r["end"]))
            if used_lines + cost <= budget["max_source_lines"]:
                p.detail = level
                used_lines += cost
                if level != want:
                    p.downgraded_from = want
                    B.downgraded.append({"id": p.id, "from": want, "to": level, "limit": "max_source_lines"})
                break
    B.primaries = kept_primary

    def take_text_items(items: list[dict], section: str) -> list[dict]:
        nonlocal used_lines
        out, stopped = [], False
        for it in items:
            key = it.get("node") or f"{it['ref']['file']}:{it['ref']['start']}"
            if stopped:
                B.omit(section, key, "max_source_lines")
                continue
            cost = 0 if it["ref"]["file"] in stale else it["ref"]["end"] - it["ref"]["start"] + 1
            if used_lines + cost > budget["max_source_lines"]:
                stopped = True
                B.omit(section, key, "max_source_lines")
                continue
            used_lines += cost
            out.append(it)
        return out

    imports_kept = take_text_items(imports_list, "imports")
    consts_kept = take_text_items(consts_list, "constants")

    sections_fn: dict[str, list[Rel]] = {"callers": [], "callees": []}
    stopped = {"callers": False, "callees": False}
    order = [("callers", r) for r in callers_all if r.depth == 1] + [("callees", r) for r in callees_all if r.depth == 1]
    deeper = sorted([("callers", r) for r in callers_all if r.depth > 1], key=lambda x: x[1].depth) + \
        sorted([("callees", r) for r in callees_all if r.depth > 1], key=lambda x: x[1].depth)
    for section, r in order + deeper:
        if stopped[section] or used_fn + 1 > budget["max_functions"]:
            stopped[section] = True
            B.omit(section, r.id, "max_functions")
            continue
        used_fn += 1
        sections_fn[section].append(r)
    if callers_beyond:
        B.by_limit["caller_depth"] += callers_beyond
    if callees_beyond:
        B.by_limit["callee_depth"] += callees_beyond

    # ---- assemble, then budget pass B: estimated tokens
    st = {"callers": sections_fn["callers"], "callees": sections_fn["callees"], "imports": imports_kept,
          "constants": consts_kept, "tests": tests_all, "fr_cap": None, "items_cap": OMITTED_ITEMS_SENT}
    not_analysed = not_analysed if not_analysed is not None else files_not_analysed(ix.root, ix.files)

    def assemble() -> dict:
        return _assemble(B, st, stale, not_analysed, used_lines, callers_beyond, callees_beyond)

    res = assemble()
    reductions = _reductions(B, st)
    over = False
    while wire.est_tokens(len(wire.canonical(res))) > budget["max_tokens"]:
        step = next(reductions, None)
        if step is None:
            over = True
            break
        step()
        res = assemble()
    if over:  # the flag adds characters: re-measure so stats still describe the exact text
        res["stats"]["budget"]["over_budget"] = True
        for _ in range(6):
            m = wire.measure(res, wire.canonical(res))
            if res["stats"]["chars"] == m["chars"]:
                break
            res["stats"].update(chars=m["chars"], est_tokens=m["est_tokens"], sections=m["sections"])
    return res


def _reductions(B: _Builder, st: dict):
    """Lowest priority first. Each yielded callable removes or downgrades one thing and records it."""
    def fewer_items():
        st["items_cap"] = OMITTED_ITEMS_MIN
    yield fewer_items
    for section in ("callees", "callers"):
        while any(r.depth > 1 for r in st[section]):
            r = max((r for r in st[section] if r.depth > 1), key=lambda r: (r.depth, r.id))

            def drop(section=section, r=r):
                st[section].remove(r)
                B.omit(section, r.id, "max_tokens")
            yield drop
    while True:
        cap = st["fr_cap"]
        total = B._fr_total
        if (cap if cap is not None else total) <= 0:
            break

        def cut_fr():
            cur = st["fr_cap"] if st["fr_cap"] is not None else B._fr_total
            st["fr_cap"] = cur - 1
        yield cut_fr
    for section, key in (("tests", "node"), ("callees", None), ("callers", None), ("constants", "node"),
                         ("imports", None)):
        while st[section]:
            def drop_last(section=section, key=key):
                it = st[section].pop()
                ident = it.id if isinstance(it, Rel) else (it.get("node") or f"{it['ref']['file']}:{it['ref']['start']}")
                B.omit(section, ident, "max_tokens")
            yield drop_last
    for p in reversed(B.primaries):
        while p.detail != "signatures":
            def downgrade(p=p):
                new = "snippets" if p.detail == "full_functions" else "signatures"
                B.downgraded.append({"id": p.id, "from": p.detail, "to": new, "limit": "max_tokens"})
                p.downgraded_from = p.downgraded_from or p.detail
                p.detail = new
            yield downgrade
    while len(B.primaries) > 1:
        def drop_primary():
            p = B.primaries.pop()
            B.omit("primary", p.id, "max_tokens")
        yield drop_primary


def _assemble(B: _Builder, st: dict, stale: set[str], not_analysed: dict, used_lines_a: int,
              callers_beyond: int, callees_beyond: int) -> dict:
    ix, q, fresh = B.ix, B.q, B.fresh
    wrap = wire.wrap

    def sig(nid: str):
        return wrap(ix.nodes[nid].get("signature"))

    def loc(nid: str) -> dict:
        r = ix.node_ref(nid)
        return {"file": r["file"], "start": r["start"], "end": r["end"]} if r else {}

    used_lines = 0
    primary = []
    for p in B.primaries:
        n = ix.nodes[p.id]
        f = n["file"]
        item: dict[str, Any] = {
            "id": p.id, "kind": n["kind"], "language": n["language"], "name": n["name"], "qualname": ix.qualname(p.id),
            **loc(p.id), "signature": sig(p.id), "certainty": p.certainty, "candidate": p.certainty == "candidate",
            "reason": p.reason, "evidence": p.evidence, "detail": p.detail, "stale": f in stale,
        }
        if p.score is not None:
            item["score"] = p.score
        if p.downgraded_from:
            item["downgraded_from"] = p.downgraded_from
        r = ix.node_ref(p.id)
        if p.detail == "full_functions" and f not in stale:
            item["source"] = wrap(B.lines(f, r["start"], r["end"]))
            used_lines += r["end"] - r["start"] + 1
        elif p.detail == "snippets" and f not in stale:
            item["snippets"] = [{"start": a, "end": b, "text": wrap(B.lines(f, a, b)),
                                 "why": "focus lines" if p.focus_lines else "first lines"}
                                for a, b in _snippet_ranges(p.focus_lines, r["start"], r["end"])]
            used_lines += sum(s["end"] - s["start"] + 1 for s in item["snippets"])
        primary.append(item)

    imports = []
    for it in st["imports"]:
        r = it["ref"]
        s = r["file"] in stale
        imports.append({"file": r["file"], "start": r["start"], "end": r["end"],
                        "text": None if s else wrap(B.lines(r["file"], r["start"], r["end"])),
                        "used_by": sorted(it["used_by"]), "targets": sorted(it["targets"]), "stale": s})
        used_lines += 0 if s else r["end"] - r["start"] + 1
    constants = []
    for c in st["constants"]:
        r = c["ref"]
        s = r["file"] in stale
        constants.append({"id": c["node"], "name": c["name"], "file": r["file"], "start": r["start"], "end": r["end"],
                          "text": None if s else wrap(B.lines(r["file"], r["start"], r["end"])),
                          "used_by": sorted(c["used_by"]), "stale": s})
        used_lines += 0 if s else r["end"] - r["start"] + 1

    def edge_stale(e: dict) -> bool:
        ends = {B.file_of(e["from"]), B.file_of(e["to"])}
        if e["site"]:
            ends.add(e["site"]["file"])
        return bool(ends & stale)

    def rel_item(r: Rel, impact: bool) -> dict:
        n = ix.nodes[r.id]
        out: dict[str, Any] = {"id": r.id, "language": n["language"], "name": n["name"], "depth": r.depth, "of": r.of,
                               "edge": {**r.edge, "stale": edge_stale(r.edge)}, "external": r.external,
                               "stale": (n["file"] in stale) if n["file"] else False}
        if not r.external:
            out.update(loc(r.id))
            out["signature"] = sig(r.id)
        if impact:
            out["may_be_affected"] = True
        return out

    impact = q["kind"] == "assess_impact"
    callers = [rel_item(r, impact) for r in st["callers"]]
    callees = [rel_item(r, False) for r in st["callees"]]

    tests = [{"id": t["node"], "file": t["ref"]["file"], "start": t["ref"]["start"], "end": t["ref"]["end"],
              "name": ix.nodes[t["node"]]["name"], "related_to": t["related_to"], "why": t["evidence"],
              "lines": t["lines"], "stale": t["ref"]["file"] in stale} for t in st["tests"]]

    # File relationships among the files of the returned functions and tests.
    bundle_files = {x["file"] for x in primary + callers + callees + tests if x.get("file")}
    fr_all = file_relationships(ix, bundle_files, stale) if "file_relationships" in B.inc else []
    B._fr_total = len(fr_all)
    cap = st["fr_cap"]
    fr = fr_all if cap is None else fr_all[:cap]
    omitted_fr = len(fr_all) - len(fr)

    affected = None
    if impact:
        acc: dict[str, dict] = {}
        pfiles = {x["file"] for x in primary}
        for c in callers:
            f = c.get("file")
            if not f or f in pfiles:
                continue
            a = acc.setdefault(f, {"file": f, "language": c["language"], "via": [], "min_depth": c["depth"],
                                   "provenance": {"static": 0, "inferred": 0}})
            a["via"].append(c["id"])
            a["min_depth"] = min(a["min_depth"], c["depth"])
            a["provenance"][c["edge"]["provenance"]] = a["provenance"].get(c["edge"]["provenance"], 0) + 1
        affected = [{**a, "via": sorted(a["via"]), "stale": a["file"] in stale} for _, a in sorted(acc.items())]

    returned_edges = [c["edge"] for c in callers + callees]
    mapping_out = None
    if B.mapping is not None:
        m = B.mapping
        mapping_out = {
            "mode": m["input"]["mode"], "exception": m["exception"],
            "frames": [{k: f.get(k) for k in ("index", "file", "line", "function", "status", "certainty", "matches",
                                              "resolved_by", "warnings")} for f in m["frames"]],
            "call_path": {"steps": [{"from": s["from"], "to": s["to"], "edge": _edge_from_view(s["edge"])}
                                    for s in m["call_path"]["steps"]],
                          "gaps": [{"from": g["from"], "to": g["to"], "reason": g["reason"]} for g in m["call_path"]["gaps"]]},
            "unmatched": m["unmatched"],
        }
        returned_edges += [s["edge"] for s in mapping_out["call_path"]["steps"]]

    counts = dict(B.counts)
    counts["file_relationships"] += omitted_fr
    omitted = {
        "counts": counts,
        "by_limit": dict(B.by_limit, max_tokens=B.by_limit["max_tokens"] + omitted_fr),
        "downgraded": list(B.downgraded),
        "frontier": {"callers_beyond_depth": callers_beyond, "callees_beyond_depth": callees_beyond},
        "items": B.omitted_items[:st["items_cap"]],
        "items_truncated": B._items_truncated or len(B.omitted_items) > st["items_cap"],
        "excluded_sections": [s for s in SECTIONS if s not in B.inc],
    }
    all_files = sorted(bundle_files | {i["file"] for i in imports} | {c["file"] for c in constants})
    freshness = fresh.block(all_files)
    coverage = _coverage(B, primary, callees, returned_edges, mapping_out, bundle_files, not_analysed, freshness,
                         callers_beyond + callees_beyond)
    res: dict[str, Any] = {
        "bundle_id": "b-" + hashlib.sha256((wire.canonical(q) + fresh.revision).encode()).hexdigest()[:16],
        "kind": q["kind"], "graph_revision": fresh.revision, "analysed_at": fresh.analysed_at,
        "languages_in_graph": sorted(ix.doc["project"].get("languages") or []),
        "not_exhaustive": True, "notice": NOTICE,
        "primary": primary, "imports": imports, "constants": constants, "callers": callers, "callees": callees,
        "file_relationships": fr, "tests": tests, "omitted": omitted, "coverage": coverage, "freshness": freshness,
        "next_steps": _next_steps(B, primary, omitted, coverage, freshness),
    }
    if mapping_out is not None:
        res["mapping"] = mapping_out
    if B.search_info is not None:
        res["search"] = B.search_info
    if affected is not None:
        res["affected_files"] = affected
    m = wire.measure(res)
    whole = sorted({x["file"] for x in primary + callers + callees if x.get("file")})
    wf_chars = sum(_file_chars(ix, f) for f in whole)
    res["stats"] = {
        "chars": m["chars"], "est_tokens": m["est_tokens"], "estimator": wire.ESTIMATOR, "sections": m["sections"],
        "items": {"primary": len(primary), "callers": len(callers), "callees": len(callees), "imports": len(imports),
                  "constants": len(constants), "tests": len(tests), "file_relationships": len(fr)},
        "source_lines": used_lines,
        "whole_file_reference": {"files": whole, "chars": wf_chars, "est_tokens": wire.est_tokens(wf_chars),
                                 "label": "size of the complete files containing the returned functions, for scale only"},
        "budget": {**q["budget"], "used_functions": len(primary) + len(callers) + len(callees),
                   "used_source_lines": used_lines, "over_budget": False},
        "note": "chars, est_tokens and sections measure this complete result as sent, including this stats block",
    }
    # The stats block is part of what is sent, so solve for a fixed point (digits change the length).
    for _ in range(6):
        m = wire.measure(res, wire.canonical(res))
        if (res["stats"]["chars"], res["stats"]["sections"]) == (m["chars"], m["sections"]):
            break
        res["stats"].update(chars=m["chars"], est_tokens=m["est_tokens"], sections=m["sections"])
    return res


def _edge_from_view(v: dict) -> dict:
    out = {"from": v["from"], "to": v["to"], "kind": v["kind"], "provenance": v["provenance"], "site": v["site"]}
    reason = (v.get("metadata") or {}).get("reason")
    if reason:
        out["reason"] = reason
    return out


def _file_chars(ix: GraphIndex, rel: str) -> int:
    try:
        return len((ix.root / rel).read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return 0


def file_relationships(ix: GraphIndex, files: set[str], stale: set[str]) -> list[dict]:
    """File-level aggregation (same rules as the map): calls and imports between different files."""
    groups: dict[tuple[str, str, str], dict] = {}
    for e in ix.doc["edges"]:
        if e["kind"] not in FILE_EDGE_KINDS:
            continue
        a, b = ix.nodes.get(e["from"]), ix.nodes.get(e["to"])
        if not a or not b or a["kind"] == "external" or b["kind"] == "external":
            continue
        fa, fb = a["file"], b["file"]
        if fa == fb or fa not in files or fb not in files:
            continue
        g = groups.setdefault((fa, fb, e["kind"]), {
            "from_file": fa, "to_file": fb, "from_language": a["language"], "to_language": b["language"],
            "kind": e["kind"], "count": 0, "static": 0, "inferred": 0, "stale": fa in stale or fb in stale})
        g["count"] += 1
        g[e["provenance"]] = g.get(e["provenance"], 0) + 1
    return [groups[k] for k in sorted(groups)]


def _coverage(B: _Builder, primary, callees, edges, mapping, bundle_files, not_analysed, freshness,
              frontier: int) -> dict:
    ix = B.ix
    notes: list[dict] = [{"code": "not_exhaustive", "text": COVERAGE_TEXT["not_exhaustive"]}]

    def note(code: str, ids: list[str] | None = None) -> None:
        n: dict[str, Any] = {"code": code, "text": COVERAGE_TEXT[code]}
        if ids:
            n["ids"] = sorted(set(ids))[:20]
        notes.append(n)

    if not primary:
        note("no_primary")
    cands = [p["id"] for p in primary if p["candidate"]]
    if cands:
        note("candidates_not_confirmed", cands)
    inferred = [e for e in edges if e["provenance"] == "inferred"]
    if inferred:
        note("inferred_edges", [e["from"] for e in inferred])
    dyn = [e for e in inferred if e.get("reason") in DYNAMIC_REASONS]
    if dyn:
        note("dynamic_dispatch", [e["from"] for e in dyn])
    refl = [e for e in inferred if e.get("reason") == "reflection"]
    if refl:
        note("reflection", [e["from"] for e in refl])
    unresolved = []
    for f in sorted(bundle_files):
        fid = ix.files.get(f)
        if fid and any((e.get("metadata") or {}).get("reason") in UNRESOLVED_REASONS for e in ix.edges_out(fid, "imports")):
            unresolved.append(fid)
    if unresolved:
        note("unresolved_imports", unresolved)
    ext = [c["id"] for c in callees if c["external"]]
    if ext:
        note("external_calls_not_followed", ext)
    if not_analysed["count"]:
        note("files_not_analysed")
    if not _has_cross_language_edges(ix):
        note("cross_language_not_in_graph")
    if mapping and mapping["call_path"]["gaps"]:
        note("call_path_gap")
    if frontier:
        note("depth_limit")
    if freshness["stale_files"]:
        note("stale_files", [s["path"] for s in freshness["stale_files"]])
    return {"languages_analysed": sorted(ix.doc["project"].get("languages") or []),
            "files_not_analysed": not_analysed, "notes": notes}


def _has_cross_language_edges(ix: GraphIndex) -> bool:
    cached = getattr(ix, "_cross_lang", None)
    if cached is None:
        cached = False
        for e in ix.doc["edges"]:
            a, b = ix.nodes.get(e["from"]), ix.nodes.get(e["to"])
            if a and b and a["language"] != b["language"]:
                cached = True
                break
        ix._cross_lang = cached  # type: ignore[attr-defined]
    return cached


def _next_steps(B: _Builder, primary, omitted, coverage, freshness) -> list[dict]:
    steps: list[dict] = []
    if not primary:
        steps.append({"kind": "native", "text": "Nothing matched in the graph: search the repository with your own tools, "
                                                "or retry with other words or hints (symbols, files, nodes)."})
    cands = [p for p in primary if p["candidate"]]
    if cands:
        steps.append({"kind": "codemind", "tool": "get_function", "args": {"node": cands[0]["id"]},
                      "text": "Candidates are unconfirmed: read the top candidate (get_function, or your own file tools) to confirm."})
    for section, tool in (("callers", "get_callers"), ("callees", "get_callees")):
        if omitted["counts"][section] or omitted["frontier"][f"{section}_beyond_depth"]:
            ids = [p["id"] for p in primary][:1]
            if ids:
                steps.append({"kind": "codemind", "tool": tool, "args": {"node": ids[0]},
                              "text": f"Some {section} were omitted or lie beyond the depth: call {tool}, "
                                      f"or repeat this bundle with a larger budget."})
    if omitted["counts"]["primary"]:
        steps.append({"kind": "codemind", "tool": "get_context_bundle",
                      "text": "More matches were found than returned: narrow the task, add hints, or raise budget.max_functions."})
    if omitted["downgraded"]:
        p = omitted["downgraded"][0]["id"]
        steps.append({"kind": "codemind", "tool": "get_function", "args": {"node": p},
                      "text": "Some sources were reduced to fit the budget: get_function returns the complete source."})
    if freshness["stale_files"]:
        steps.append({"kind": "native", "text": "Read the stale files with your own tools: "
                      + ", ".join(s["path"] for s in freshness["stale_files"][:10])})
        steps.append({"kind": "codemind", "tool": "refresh_graph", "text": "Or call refresh_graph to re-analyse the project."})
    na = coverage["files_not_analysed"]
    if na["count"]:
        exts = ", ".join(sorted(na["by_extension"]))[:200]
        steps.append({"kind": "native", "text": f"CodeMind has no graph for these file types ({exts}); search them with your own tools."})
    steps.append({"kind": "native", "text": "Use your own file search and reading for anything not covered here."})
    return steps
