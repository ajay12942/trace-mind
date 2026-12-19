"""Error-to-function mapping with honest certainty levels. Language-neutral.

Certainty:
  direct     a resolved file + line inside a function (innermost), names agree
  symbol     only a name is usable; every matching function is returned
  candidate  plain message; deterministic search, scored, never confirmed
  selected   the developer picked the node

Nothing is guessed: frames that cannot be mapped are reported in ``unmatched``,
and the call path uses only existing graph edges (missing links are ``gaps``).
"""

from __future__ import annotations

import re
from typing import Any

from codemind.adapters.base import PLACEHOLDER, ParsedTrace, TraceFrame
from codemind.core.context.index import ENGINE_VERSION, GraphIndex, edge_view

SYMBOL_INPUT = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
MAX_CANDIDATES = 10
MAX_SEARCH_CHARS = 4000
STOP_WORDS = frozenset(
    "the and for with from that this was were are not but has have had got must should could would can "
    "cannot into onto out off than then there their its error errors exception failed failure invalid "
    "value values none null true false given expected unable while when where which what why how".split()
)
POINTS = {"string_literal": 6, "string_literal_words": 3, "name": 5, "qualified_name_part": 2}
MAX_POINTS_FIXED = POINTS["string_literal"] + POINTS["name"] + POINTS["qualified_name_part"]


class MappingError(ValueError):
    """Bad input (unknown node, empty text)."""


# --------------------------------------------------------------------------- entry point


def map_error(index: GraphIndex, text: str | None = None, node: str | None = None) -> dict[str, Any]:
    if (text is None) == (node is None):
        raise MappingError("give exactly one of 'text' or 'node'")
    if node is not None:
        return _map_node(index, node)
    if not text or not text.strip():
        raise MappingError("'text' is empty")

    for lang in sorted(index.adapters):
        trace = index.adapters[lang].parse_trace(text)
        if trace is None:
            continue
        if trace.frames:
            return _map_trace(index, trace)
        return _map_message(index, trace.exception_message or "", trace, lang)

    stripped = text.strip()
    if SYMBOL_INPUT.match(stripped):
        return _map_symbol(index, stripped)
    return _map_message(index, stripped, None, None)


def _result(mode: str, language: str | None, exception: dict | None, frames=(), matches=(), unmatched=(),
            call_path=None) -> dict[str, Any]:
    return {
        "engine_version": ENGINE_VERSION,
        "input": {"mode": mode, "language": language},
        "exception": exception,
        "frames": list(frames),
        "matches": list(matches),
        "unmatched": list(unmatched),
        "call_path": call_path or {"steps": [], "gaps": []},
    }


def _match(index: GraphIndex, nid: str, certainty: str, evidence: list, score: float | None = None,
           warnings: list | None = None) -> dict:
    n = index.nodes[nid]
    return {
        "node": nid, "kind": n["kind"], "name": n["name"], "certainty": certainty, "score": score,
        "ref": index.node_ref(nid), "evidence": evidence, "warnings": sorted(set(warnings or [])),
    }


# --------------------------------------------------------------------------- node input


def _map_node(index: GraphIndex, nid: str) -> dict:
    n = index.node(nid)
    if n is None:
        raise MappingError(f"no node: {nid}")
    if n["kind"] == "external":
        raise MappingError(f"external nodes have no source in the project: {nid}")
    return _result("node", n["language"], None, matches=[_match(index, nid, "selected", [{"type": "selected"}])])


# --------------------------------------------------------------------------- file resolution


def resolve_file(index: GraphIndex, path: str) -> tuple[str | None, str, list[str]]:
    """Return (rel_path | None, how, ambiguous_candidates).

    how: absolute | relative | suffix | suffix_basename | file_not_in_project | ambiguous_path
    """
    norm = path.replace("\\", "/")
    folded = {index.norm_path(rel): rel for rel in index.files}
    root = index.root.as_posix().rstrip("/")
    is_abs = norm.startswith("/") or bool(re.match(r"^[A-Za-z]:/", norm))
    if is_abs and index.norm_path(norm).startswith(index.norm_path(root) + "/"):
        rel = folded.get(index.norm_path(norm[len(root) + 1:]))
        return (rel, "absolute", []) if rel else (None, "file_not_in_project", [])
    if not is_abs:
        rel = folded.get(index.norm_path(re.sub(r"^(\./)+", "", norm)))
        if rel:
            return rel, "relative", []

    segs = [s for s in index.norm_path(norm).split("/") if s and s != "."]
    best, cands = 0, []
    for fold, rel in sorted(folded.items(), key=lambda kv: kv[1]):
        fsegs = fold.split("/")
        k = 0
        while k < min(len(segs), len(fsegs)) and segs[-1 - k] == fsegs[-1 - k]:
            k += 1
        if k > best:
            best, cands = k, [rel]
        elif k == best and k > 0:
            cands.append(rel)
    if best == 0:
        return None, "file_not_in_project", []
    if len(cands) > 1:
        return None, "ambiguous_path", cands
    return cands[0], ("suffix" if best >= 2 else "suffix_basename"), []


# --------------------------------------------------------------------------- symbol lookup


def symbol_matches(index: GraphIndex, query: str, files: set[str] | None = None) -> list[str]:
    out = []
    for nid in index.functions():
        n = index.nodes[nid]
        if files is not None and n["file"] not in files:
            continue
        full = index.full_name(nid)
        if full == query or full.endswith("." + query) or index.qualname(nid) == query:
            out.append(nid)
    return out


def _map_symbol(index: GraphIndex, query: str) -> dict:
    hits = symbol_matches(index, query)
    how = "qualified" if "." in query else "simple"
    warnings = ["ambiguous_name"] if len(hits) > 1 else []
    matches = [_match(index, nid, "symbol", [{"type": "name", "query": query, "matched": how,
                                              "alternatives": len(hits)}], warnings=warnings) for nid in hits]
    unmatched = [] if hits else [{"query": query, "reason": "no_function_named"}]
    return _result("symbol", None, None, matches=matches, unmatched=unmatched)


# --------------------------------------------------------------------------- traceback


def _map_trace(index: GraphIndex, trace: ParsedTrace) -> dict:
    adapter = index.adapters[trace.language]
    frames_out: list[dict] = []
    matches: dict[str, dict] = {}
    unmatched: list[dict] = []
    direct_node: dict[int, str] = {}  # frame index -> node id, direct frames only

    def add(nid: str, certainty: str, ev: dict, warnings: list | None = None, alternatives: int = 1) -> None:
        if nid not in matches:
            matches[nid] = _match(index, nid, certainty, [], warnings=warnings)
        m = matches[nid]
        m["evidence"].append(ev)
        rank = {"direct": 0, "symbol": 1}
        if rank.get(certainty, 9) < rank.get(m["certainty"], 9):
            m["certainty"] = certainty  # the same node seen directly elsewhere: direct wins
        m["warnings"] = sorted(set(m["warnings"]) | set(warnings or []))
        if alternatives > 1:
            m["warnings"] = sorted(set(m["warnings"]) | {"ambiguous_name"})

    for f in trace.frames:
        fo: dict[str, Any] = {
            "index": f.index, "chain": f.chain, "raw": f.raw, "file": f.file, "line": f.line,
            "function": f.function, "code": f.code, "scope": f.scope,
            "status": "unmatched", "resolved_file": None, "resolved_by": None,
            "external_reason": None, "matches": [], "certainty": None, "warnings": [],
        }
        frames_out.append(fo)
        ext = adapter.external_frame(f.file, index.root) if f.file else None
        if ext:
            fo.update(status="external", external_reason=ext)
            continue
        rel, how, amb = resolve_file(index, f.file) if f.file else (None, "file_not_in_project", [])
        fo["resolved_file"], fo["resolved_by"] = rel, how if rel else None
        if how == "suffix_basename":
            fo["warnings"].append("resolved_by_file_name_only")

        if rel is None:
            # No usable file: only the function name is left (symbol), limited to the tied files if ambiguous.
            reason = how
            hits = symbol_matches(index, f.function, set(amb) if amb else None) \
                if f.scope == "function" and f.function else []
            if hits:
                for nid in hits:
                    add(nid, "symbol", {"type": "frame_name", "frame": f.index, "name": f.function,
                                        "reason": reason}, alternatives=len(hits))
                fo.update(status="mapped", matches=hits, certainty="symbol", warnings=fo["warnings"] + [reason])
            else:
                u = {"frame": f.index, "reason": reason, "file": f.file, "line": f.line, "function": f.function}
                if amb:
                    u["candidates"] = amb
                unmatched.append(u)
            continue

        ev = {"type": "frame", "frame": f.index, "file": rel, "line": f.line}
        span = index.innermost(rel, f.line) if f.line else None
        if f.scope == "module":
            nid = index.files[rel]
            add(nid, "direct", dict(ev, scope="module"))
            fo.update(status="mapped", matches=[nid], certainty="direct")
            direct_node[f.index] = nid
            continue
        if span is not None:
            sname = index.nodes[span.id]["name"]
            if f.scope in ("anonymous", "unknown") or f.function == sname:
                add(span.id, "direct", ev)
                fo.update(status="mapped", matches=[span.id], certainty="direct")
                direct_node[f.index] = span.id
                continue
            warning = "name_line_mismatch"
        elif f.scope == "unknown":
            nid = index.files[rel]
            add(nid, "direct", dict(ev, scope="module"))
            fo.update(status="mapped", matches=[nid], certainty="direct")
            direct_node[f.index] = nid
            continue
        else:
            warning = "line_outside_function"
        # Line and name disagree, or the line is outside every definition: never "direct".
        hits = symbol_matches(index, f.function, {rel}) if f.scope == "function" and f.function else []
        if hits:
            for nid in hits:
                add(nid, "symbol", {"type": "frame_name", "frame": f.index, "name": f.function, "file": rel,
                                    "line": f.line, "reason": warning}, [warning], alternatives=len(hits))
            fo.update(status="mapped", matches=hits, certainty="symbol", warnings=fo["warnings"] + [warning])
        else:
            unmatched.append({"frame": f.index, "reason": warning, "file": f.file, "line": f.line,
                              "function": f.function})

    exception = {"type": trace.exception_type, "message": trace.exception_message,
                 "chained": [{"type": t, "message": m} for t, m in trace.chained]}
    return _result("traceback", trace.language, exception, frames_out, matches.values(), unmatched,
                   call_path(index, trace.frames, frames_out, direct_node))


def call_path(index: GraphIndex, frames: tuple[TraceFrame, ...], frames_out: list[dict],
              direct_node: dict[int, str]) -> dict:
    """Edges between consecutive direct frames of each chain, from the graph only."""
    steps: list[dict] = []
    gaps: list[dict] = []
    for chain in sorted({f.chain for f in frames}, reverse=True):  # printed order: earliest chain first
        prev: TraceFrame | None = None
        between: set[str] = set()
        for f in (f for f in frames if f.chain == chain):
            if f.index not in direct_node:
                between.add("external_between" if frames_out[f.index]["status"] == "external" else "unmapped_between")
                continue
            if prev is not None:
                a, b = direct_node[prev.index], direct_node[f.index]
                if between:
                    reason = "external_between" if "external_between" in between else "unmapped_between"
                    gaps.append({"from": a, "to": b, "frames": [prev.index, f.index], "reason": reason})
                else:
                    e = _pick_edge(index, a, b, prev.line)
                    if e is None:
                        gaps.append({"from": a, "to": b, "frames": [prev.index, f.index], "reason": "no_edge_in_graph"})
                    else:
                        steps.append({"from": a, "to": b, "frames": [prev.index, f.index], "edge": edge_view(e)})
            prev, between = f, set()
    return {"steps": steps, "gaps": gaps}


def _pick_edge(index: GraphIndex, a: str, b: str, line: int | None) -> dict | None:
    cands = [e for e in index.edges_out(a, "calls") if e["to"] == b]
    if not cands:
        return None
    at_line = [e for e in cands if e["site"] and e["site"]["line"] == line]
    for group in (at_line, [e for e in cands if e["provenance"] == "static"], cands):
        if group:
            return group[0]  # graph order breaks ties
    return None


# --------------------------------------------------------------------------- candidate search


def search_terms(message: str) -> tuple[list[str], list[str]]:
    """(phrases, words): quoted phrases and identifier-like words, lower-cased, sorted, de-duplicated."""
    msg = message[:MAX_SEARCH_CHARS]
    phrases = sorted({(a or b).strip().lower() for a, b in re.findall(r"'([^'\n]{3,}?)'|\"([^\"\n]{3,}?)\"", msg)
                      if (a or b).strip()})
    words = sorted({w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", msg)
                    if len(w) >= 3 and w.lower() not in STOP_WORDS})
    return phrases, words


def _literal_match(lit: str, message: str, msg_words: set[str]) -> str | None:
    """'string_literal' if the literal (placeholders = anything) occurs in the message,
    'string_literal_words' if >= 60 % of its words do, else None."""
    static = lit.replace(PLACEHOLDER, "")
    if len(static.strip()) >= 8:
        pattern = ".*?".join(re.escape(p) for p in lit.split(PLACEHOLDER))
        if re.search(pattern, message, re.I | re.S):
            return "string_literal"
    lit_words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", static)
                 if len(w) >= 3 and w.lower() not in STOP_WORDS}
    if len(lit_words) >= 3 and len(lit_words & msg_words) / len(lit_words) >= 0.6:
        return "string_literal_words"
    return None


def _function_tokens(index: GraphIndex) -> dict[str, list]:
    cache = getattr(index, "_fn_tokens", None)
    if cache is None:
        cache = {}
        for rel in sorted(index.files):
            for t in index.tokens(rel):
                span = index.innermost(rel, t.line, ("function",))
                if span is not None:
                    cache.setdefault(span.id, []).append(t)
        index._fn_tokens = cache  # type: ignore[attr-defined]
    return cache


def _map_message(index: GraphIndex, message: str, trace: ParsedTrace | None, language: str | None) -> dict:
    exception = None
    if trace is not None:
        exception = {"type": trace.exception_type, "message": trace.exception_message, "chained": []}
    phrases, words = search_terms(message)
    msg = message[:MAX_SEARCH_CHARS]
    word_set = set(words)
    terms = sorted(set(words) | set(phrases))
    max_points = MAX_POINTS_FIXED + len(words)
    fn_tokens = _function_tokens(index)
    scored: list[tuple[float, str, dict]] = []
    for nid in index.functions():
        n = index.nodes[nid]
        toks = fn_tokens.get(nid, [])
        hits: list[dict] = []
        points = 0
        best: tuple | None = None
        for t in toks:
            if t.kind == "string":
                kind = _literal_match(t.text, msg, word_set)
                if kind and (best is None or POINTS[kind] > POINTS[best[0]]):
                    best = (kind, t)
        if best is not None:
            kind, t = best
            points += POINTS[kind]
            hits.append({"kind": kind, "line": t.line, "text": t.text.replace(PLACEHOLDER, "{…}")})
        name = n["name"].lower()
        if name in word_set or name in phrases:
            points += POINTS["name"]
            hits.append({"kind": "name", "term": name})
        else:
            qual = index.qualname(nid).lower()
            part = next((t for t in terms if len(t) >= 4 and t in qual), None)
            if part:
                points += POINTS["qualified_name_part"]
                hits.append({"kind": "qualified_name_part", "term": part})
        first_line: dict[str, int] = {}
        for t in toks:
            if t.kind == "identifier":
                low = t.text.lower()
                if low in word_set and low not in first_line:
                    first_line[low] = t.line
        for w in sorted(first_line):
            hits.append({"kind": "identifier", "term": w, "line": first_line[w]})
        points += len(first_line)
        if points == 0 or max_points == 0:
            continue
        score = round(points / max_points, 3)
        scored.append((score, nid, {"type": "search", "terms": words, "phrases": phrases, "hits": hits}))
    scored.sort(key=lambda s: (-s[0], s[1]))
    matches = [_match(index, nid, "candidate", [ev], score) for score, nid, ev in scored[:MAX_CANDIDATES]]
    unmatched = [] if matches else [{"reason": "no_candidates", "terms": words, "phrases": phrases}]
    return _result("message", language, exception, matches=matches, unmatched=unmatched)
