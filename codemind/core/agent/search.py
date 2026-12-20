"""Deterministic task search for understand_feature / locate_implementation / assess_impact.

No language model. Each function or class node is described by word parts taken
from its qualified name, its file path, the identifiers and string literals inside
it (from the adapters' ``tokens``), split at snake_case / CamelCase boundaries and
reduced by a fixed suffix stemmer. A query term's weight is its inverse document
frequency over those nodes, so words that occur everywhere count for little.

points(node) = Σ_terms w(t) · (3·in_name + 1·in_path + 1·in_identifiers + 1·in_literals)
             + 6·w̄ if a string literal matches the task text (Phase 3 rule)
             + hint bonuses (hint_symbol 8·w̄, hint_file 3·w̄)
score = points / (6·Σ w(t) + 6·w̄ + bonuses available), rounded to 3 decimals.

Every search result is a *candidate*. Language-neutral.
"""

from __future__ import annotations

import math
import re
from typing import Any

from codemind.adapters.base import PLACEHOLDER
from codemind.core.context.index import GraphIndex
from codemind.core.context.mapping import STOP_WORDS, _function_tokens, _literal_match, symbol_matches

SEARCHABLE = ("function", "class")
WEIGHTS = {"name": 3, "path": 1, "identifier": 1, "literal": 1}
LITERAL_MATCH = 6
HINT_SYMBOL = 8
HINT_FILE = 3
EXTRA_STOP = frozenset("how does do did where which code function functions class method implementation "
                       "implemented implement feature work works find show use used using about also all any "
                       "change changes add new".split())
_SUFFIXES = ("ations", "ation", "ings", "ing", "ies", "ed", "es", "s")


def stem(word: str) -> str:
    w = word.lower()
    for suf in _SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 2:
            w = w[: -len(suf)] + ("y" if suf == "ies" else "")
            break
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    return w


def parts(text: str) -> set[str]:
    """Word parts: split at non-alphanumerics and at lower→Upper boundaries (camelCase),
    never inside an all-caps run, so "FOSSology" stays one word and "listJobs" is two."""
    out = set()
    for chunk in re.split(r"[^A-Za-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)):
        if len(chunk) >= 2:
            out.add(stem(chunk))
    return out


def query_terms(task: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_]*", task[:4000])
    terms = set()
    for w in words:
        lw = w.lower()
        if len(lw) < 3 or lw in STOP_WORDS or lw in EXTRA_STOP:
            continue
        terms |= parts(w)
    return sorted(t for t in terms if t not in STOP_WORDS and t not in EXTRA_STOP)


def _norm_hint_file(h: str) -> tuple[str, bool]:
    p = re.sub(r"^(\./)+", "", h.replace("\\", "/"))
    return p, p.endswith("/")


def resolve_hints(index: GraphIndex, hints: dict) -> tuple[dict, list[dict]]:
    """Resolve hints against the graph. Returns (resolved, unresolved)."""
    resolved: dict[str, Any] = {"symbols": {}, "files": [], "nodes": []}
    unresolved: list[dict] = []
    for s in hints.get("symbols") or []:
        hits = symbol_matches(index, s)
        hits += [nid for nid, n in sorted(index.nodes.items())
                 if n["kind"] == "class" and (index.qualname(nid) == s or index.full_name(nid) == s
                                              or index.full_name(nid).endswith("." + s))]
        if hits:
            resolved["symbols"][s] = sorted(set(hits))
        else:
            unresolved.append({"hint": s, "type": "symbol", "reason": "no_function_or_class_named"})
    for f in hints.get("files") or []:
        p, is_dir = _norm_hint_file(f)
        ok = any(rel.startswith(p) for rel in index.files) if is_dir else p in index.files
        if ok:
            resolved["files"].append(p)
        else:
            unresolved.append({"hint": f, "type": "file", "reason": "not_an_analysed_file_or_directory"})
    for nid in hints.get("nodes") or []:
        n = index.node(nid)
        if n is None:
            unresolved.append({"hint": nid, "type": "node", "reason": "no_such_node"})
        elif n["kind"] not in SEARCHABLE:
            unresolved.append({"hint": nid, "type": "node", "reason": f"not_a_function_or_class ({n['kind']})"})
        else:
            resolved["nodes"].append(nid)
    resolved["files"] = sorted(set(resolved["files"]))
    resolved["nodes"] = sorted(set(resolved["nodes"]))
    return resolved, unresolved


def _in_files(rel: str, files: list[str]) -> bool:
    return any(rel == f or (f.endswith("/") and rel.startswith(f)) for f in files)


def _profiles(index: GraphIndex) -> dict[str, dict[str, Any]]:
    """Per node: word-part sets for name, path, identifiers, literals (cached on the index)."""
    cache = getattr(index, "_search_profiles", None)
    if cache is not None:
        return cache
    fn_tokens = _function_tokens(index)
    cache = {}
    for nid in sorted(i for i, n in index.nodes.items() if n["kind"] in SEARCHABLE):
        n = index.nodes[nid]
        toks = fn_tokens.get(nid, [])
        ident: dict[str, int] = {}
        lit: dict[str, int] = {}
        for t in toks:
            target = ident if t.kind == "identifier" else lit
            for p in parts(t.text.replace(PLACEHOLDER, " ")):
                target.setdefault(p, t.line)
        cache[nid] = {"name": parts(index.qualname(nid)), "path": parts(n["file"] or ""),
                      "identifier": ident, "literal": lit, "strings": [t for t in toks if t.kind == "string"]}
    index._search_profiles = cache  # type: ignore[attr-defined]
    return cache


def search(index: GraphIndex, task: str, resolved: dict) -> dict[str, Any]:
    """Rank functions and classes for a task description. Returns {terms, ranked:[{node, score, evidence}]}."""
    terms = query_terms(task)
    prof = _profiles(index)
    n_docs = max(1, len(prof))
    df = {t: sum(1 for p in prof.values()
                 if t in p["name"] or t in p["path"] or t in p["identifier"] or t in p["literal"]) for t in terms}
    w = {t: math.log(1 + n_docs / (1 + df[t])) for t in terms}
    w_mean = (sum(w.values()) / len(w)) if w else 1.0
    hint_symbol_ids = {nid for ids in resolved["symbols"].values() for nid in ids}
    max_points = (sum(w.values()) * sum(WEIGHTS.values()) + LITERAL_MATCH * w_mean
                  + (HINT_SYMBOL * w_mean if hint_symbol_ids else 0)
                  + (HINT_FILE * w_mean if resolved["files"] else 0))
    msg = task[:4000]
    msg_words = {x.lower() for x in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", msg)}
    ranked = []
    for nid, p in prof.items():
        hits: list[dict] = []
        points = 0.0
        textual = False
        for t in terms:
            for field, weight in WEIGHTS.items():
                where = p[field]
                if t in where:
                    points += weight * w[t]
                    textual = True
                    hit: dict[str, Any] = {"kind": field, "term": t}
                    if isinstance(where, dict):
                        hit["line"] = where[t]
                    hits.append(hit)
        best = None
        for tok in p["strings"]:
            kind = _literal_match(tok.text, msg, msg_words)
            if kind == "string_literal":
                best = tok
                break
        if best is not None:
            points += LITERAL_MATCH * w_mean
            textual = True
            hits.append({"kind": "string_literal", "line": best.line, "text": best.text.replace(PLACEHOLDER, "{…}")})
        if nid in hint_symbol_ids:
            points += HINT_SYMBOL * w_mean
            textual = True
            hits.append({"kind": "hint_symbol"})
        if resolved["files"] and _in_files(index.nodes[nid]["file"] or "", resolved["files"]):
            points += HINT_FILE * w_mean
            hits.append({"kind": "hint_file"})
        if not textual or max_points <= 0:
            continue  # a hinted file alone is not a match
        ranked.append({"node": nid, "score": min(1.0, round(points / max_points, 3)),
                       "evidence": [{"type": "search", "hits": hits}]})
    ranked.sort(key=lambda r: (-r["score"], r["node"]))
    return {"terms": terms, "ranked": ranked}
