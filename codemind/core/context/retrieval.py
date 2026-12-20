"""On-demand retrieval: complete functions, neighbours, files and related material.

Read-only and restricted to the project root, with the same rules as the
workspace server's /api/source: no absolute paths, no "..", no hidden or
ignored segments, symlinks must resolve inside the root, UTF-8 text only.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from codemind.core.context.index import GraphIndex, edge_view, ref, split_lines

MAX_SOURCE_BYTES = 2 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192
IGNORED_DIRS = {"node_modules", "build", "dist", "venv", "env", "__pycache__", "site-packages", "target"}
INSTRUCTION_FILES = re.compile(r"^(readme|contributing)(\.[a-z0-9]+)?$|^(agents|claude)\.md$", re.I)
RETRIEVABLE = ("function", "class")


class RetrievalError(Exception):
    """``code`` is one of bad_request, forbidden, not_found, too_large, not_text."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _ignored(seg: str) -> bool:
    return seg.startswith(".") or seg in IGNORED_DIRS or seg.endswith(".egg-info")


def safe_resolve(root: Path, rel: str) -> tuple[Path, str]:
    """Validate a client path and resolve it inside ``root``. Returns (absolute path, normalised rel)."""
    if not rel:
        raise RetrievalError("bad_request", "missing 'path'")
    if "\0" in rel:
        raise RetrievalError("bad_request", "path contains a NUL byte")
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or ":" in norm:
        raise RetrievalError("forbidden", f"absolute paths are not allowed: {rel}")
    segs = []
    for s in norm.split("/"):
        if s in ("", "."):
            continue
        if s == "..":
            raise RetrievalError("forbidden", f"path traversal is not allowed: {rel}")
        if _ignored(s):
            raise RetrievalError("forbidden", f"hidden or ignored path is not served: {rel}")
        segs.append(s)
    if not segs:
        raise RetrievalError("bad_request", "path names no file")
    root_c = root.resolve()
    target = root_c.joinpath(*segs)
    if not target.exists():
        raise RetrievalError("not_found", f"no such file: {rel}")
    canon = target.resolve()
    try:
        inside = canon.relative_to(root_c)
    except ValueError:
        raise RetrievalError("forbidden", f"path resolves outside the project root: {rel}") from None
    if any(_ignored(p) for p in inside.parts):
        raise RetrievalError("forbidden", f"path resolves to a hidden or ignored location: {rel}")
    return canon, "/".join(segs)


def read_text(root: Path, rel: str, start: int | None = None, end: int | None = None) -> dict[str, Any]:
    """Same shape as /api/source: {path, total_lines, start, end, text, sha256}."""
    abs_path, norm = safe_resolve(root, rel)
    if not abs_path.is_file():
        raise RetrievalError("bad_request", f"not a regular file: {rel}")
    size = abs_path.stat().st_size
    if size > MAX_SOURCE_BYTES:
        raise RetrievalError("too_large", f"{rel} is {size} bytes; limit is {MAX_SOURCE_BYTES}")
    data = abs_path.read_bytes()
    if b"\0" in data[:BINARY_SNIFF_BYTES]:
        raise RetrievalError("not_text", f"{rel} looks like a binary file")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise RetrievalError("not_text", f"{rel} is not UTF-8 text") from None
    lines = split_lines(text)
    total = len(lines)
    s = 1 if start is None else start
    e = min(total if end is None else end, max(total, 1))
    if s < 1 or (end is not None and end < s):
        raise RetrievalError("bad_request", f"invalid line range {s}..{end}")
    if total and s > total:
        raise RetrievalError("bad_request", f"start line {s} is past the end of the file ({total} lines)")
    if start is None and end is None:
        body = text.removeprefix("\ufeff")
    else:
        body = "\n".join(lines[s - 1:e]) if total else ""
    return {"path": norm, "total_lines": total, "start": s if total else 0, "end": e if total else 0,
            "text": body, "sha256": hashlib.sha256(data).hexdigest()}


# --------------------------------------------------------------------------- what a function needs


def reads_closure(index: GraphIndex, starts: list[str]) -> list[tuple[dict, int]]:
    """``reads`` edges out of ``starts``, then out of every module variable reached, breadth first.

    A function needs the constants it uses, and each constant needs what its own definition reads
    (``mcp = FastMCP(...)`` needs the ``FastMCP`` import). Returns (edge, depth) pairs, depth 1 for
    the starts' own edges, in a deterministic order (starts order, then graph edge order).
    """
    out: list[tuple[dict, int]] = []
    seen = set(starts)
    frontier, depth = list(starts), 1
    while frontier:
        nxt: list[str] = []
        for owner in frontier:
            for e in index.edges_out(owner, "reads"):
                out.append((e, depth))
                to = e["to"]
                if to not in seen and index.nodes[to]["kind"] == "variable":
                    seen.add(to)
                    nxt.append(to)
        frontier, depth = nxt, depth + 1
    return out


def import_end(index: GraphIndex, rel: str, line: int) -> int:
    """Last line of the import statement starting at ``line`` (multi-line ``from x import (...)``)."""
    end = line
    for ie in index.edges_out(index.files.get(rel, ""), "imports"):
        if ie["site"] and ie["site"]["line"] == line:
            end = max(end, (ie.get("metadata") or {}).get("end_line", line))
    return end


def requirements(index: GraphIndex, nid: str) -> dict[str, Any]:
    """The complete function plus the import statements and module variables it needs, from graph edges.

    Needs = what the function reads, plus, for every constant among those, what the constant's
    definition reads, transitively. ``used_by`` names who reads each import or constant: the
    function itself, or a constant (``imports`` used only through a constant are still required).
    """
    n = index.node(nid)
    if n is None:
        raise RetrievalError("not_found", f"no node: {nid}")
    if n["kind"] not in RETRIEVABLE:
        raise RetrievalError("bad_request", f"not a function or class: {nid} ({n['kind']})")
    imports: dict[tuple[str, int], dict] = {}
    constants: dict[str, dict] = {}
    for e, _depth in reads_closure(index, [nid]):
        meta = e.get("metadata") or {}
        tgt = index.nodes[e["to"]]
        if meta.get("via") == "import":
            key = (index.nodes[e["from"]]["file"], meta["import_line"])
            entry = imports.setdefault(key, {"targets": set(), "edges": [], "used_by": set()})
            entry["targets"].add(e["to"])
            entry["edges"].append(edge_view(e))
            entry["used_by"].add(e["from"])
        if tgt["kind"] == "variable":
            c = constants.setdefault(e["to"], {"node": e["to"], "name": tgt["name"], "ref": index.node_ref(e["to"]),
                                               "edge": edge_view(e), "used_by": set()})
            c["used_by"].add(e["from"])
    import_list = []
    for rel, line in sorted(imports):
        it = imports[(rel, line)]
        import_list.append({"ref": ref(rel, line, import_end(index, rel, line)), "targets": sorted(it["targets"]),
                            "edges": it["edges"], "used_by": sorted(it["used_by"])})
    const_list = sorted(constants.values(), key=lambda c: (c["ref"]["file"], c["ref"]["start"], c["node"]))
    for c in const_list:
        c["used_by"] = sorted(c["used_by"])
    return {"node": nid, "function": index.node_ref(nid), "imports": import_list, "constants": const_list}


def get_function(index: GraphIndex, nid: str) -> dict[str, Any]:
    req = requirements(index, nid)
    n = index.nodes[nid]
    fr = req["function"]
    src = read_text(index.root, fr["file"], fr["start"], fr["end"])
    imports = []
    for imp in req["imports"]:
        r = imp["ref"]
        t = read_text(index.root, r["file"], r["start"], r["end"])
        imports.append({"ref": r, "text": t["text"], "targets": imp["targets"], "used_by": imp["used_by"],
                        "sha256": t["sha256"]})
    constants = []
    for c in req["constants"]:
        r = c["ref"]
        t = read_text(index.root, r["file"], r["start"], r["end"])
        constants.append({"node": c["node"], "name": c["name"], "ref": r, "text": t["text"],
                          "used_by": c["used_by"], "sha256": t["sha256"]})
    return {"node": nid, "kind": n["kind"], "name": n["name"], "signature": n.get("signature"), "ref": fr,
            "source": src["text"], "sha256": src["sha256"], "imports": imports, "constants": constants}


def _neighbour_list(index: GraphIndex, nid: str, direction: str) -> list[dict]:
    if index.node(nid) is None:
        raise RetrievalError("not_found", f"no node: {nid}")
    edges = index.edges_in(nid, "calls") if direction == "in" else index.edges_out(nid, "calls")
    groups: dict[str, list[dict]] = {}
    for e in edges:
        groups.setdefault(e["from"] if direction == "in" else e["to"], []).append(edge_view(e))
    out = []
    for other in sorted(groups):
        n = index.nodes[other]
        out.append({"node": other, "kind": n["kind"], "name": n["name"], "signature": n.get("signature"),
                    "ref": index.node_ref(other), "edges": groups[other]})
    return out


def get_callers(index: GraphIndex, nid: str) -> dict[str, Any]:
    return {"node": nid, "callers": _neighbour_list(index, nid, "in")}


def get_callees(index: GraphIndex, nid: str) -> dict[str, Any]:
    return {"node": nid, "callees": _neighbour_list(index, nid, "out")}


def get_related(index: GraphIndex, nid: str) -> dict[str, Any]:
    if index.node(nid) is None:
        raise RetrievalError("not_found", f"no node: {nid}")
    return {"node": nid, "tests": related_tests(index, nid), "instructions": instruction_files(index.root)}


def related_tests(index: GraphIndex, nid: str) -> list[dict]:
    """Test functions that call ``nid`` (calls_edge) or name it (name_reference), by test id."""
    n = index.nodes[nid]
    tests = []
    name = n["name"]
    for tid in sorted(i for i, t in index.nodes.items() if (t.get("metadata") or {}).get("entry_reason") == "test"):
        if tid == nid:
            continue
        if any(e["to"] == nid for e in index.edges_out(tid, "calls")):
            tests.append({"node": tid, "ref": index.node_ref(tid), "evidence": "calls_edge", "lines": []})
            continue
        r = index.node_ref(tid)
        lines = sorted({t.line for t in index.tokens(r["file"])
                        if t.kind == "identifier" and t.text == name and r["start"] <= t.line <= r["end"]})
        if lines:
            tests.append({"node": tid, "ref": r, "evidence": "name_reference", "lines": lines})
    return tests


def instruction_files(root: Path) -> list[dict]:
    """README/CONTRIBUTING/AGENTS/CLAUDE files at the root or one directory down (names only, no symlinks)."""
    found = []
    root = root.resolve()
    dirs = [root]
    try:
        dirs += sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and not _ignored(p.name))
    except OSError:
        pass
    for d in dirs:
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if INSTRUCTION_FILES.match(p.name) and p.is_file() and not p.is_symlink():
                found.append({"path": p.relative_to(root).as_posix(), "size": p.stat().st_size})
    return sorted(found, key=lambda f: f["path"])

