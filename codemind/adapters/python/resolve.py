"""Cross-file resolution for Python: turn FileRefs into calls/imports edges.

Provenance policy (see adapters/base.py for the general contract):

static    the callee name resolves through scopes and imports to exactly one
          definition in the project, or to a named stdlib/third-party/builtin
          symbol (an ``external`` node). ``self.m()`` is static only when ``m``
          is found on the class (or a project base) and no project subclass
          overrides it.
inferred  everything heuristic: ambiguous bindings, receiver types guessed from
          an assignment, ``getattr`` with a literal, dispatch tables, methods
          matched by name on an unknown receiver (at most MAX_CANDIDATES), or an
          ``<unresolved>``/``<dynamic>`` external placeholder. Each inferred
          edge carries ``metadata.reason`` and ``metadata.callee``.
"""

from __future__ import annotations

import builtins
import posixpath
import sys

from codemind.adapters.base import ParsedFile, Resolution
from codemind.adapters.python.extract import LANG, CallRef, ClassInfo, FileRefs, Scope
from codemind.core.ir.model import Edge, Graph, Node, Site, external_id, make_id

MAX_CANDIDATES = 3
MAX_DEPTH = 12
BUILTINS = frozenset(n for n in dir(builtins) if not n.startswith("_"))
STDLIB = frozenset(sys.stdlib_module_names)

# Resolved values:
#   ("node", id) ("mod", root, parts) ("ext", dotted) ("unres", text)
#   ("inst", class_id) ("dispatch", ids) ("amb", vals) ("unknown",)
UNKNOWN = ("unknown",)


class Resolver:
    def __init__(self, graph: Graph, parsed: list[ParsedFile]):
        self.graph = graph
        self.files: dict[str, FileRefs] = {p.file.rel_path: p.refs for p in parsed if p.refs is not None}
        self.known = {p.file.rel_path for p in parsed}
        self.dirs: set[str] = set()
        for rel in self.known:
            d = posixpath.dirname(rel)
            while d:
                self.dirs.add(d)
                d = posixpath.dirname(d)
        self.classes: dict[str, ClassInfo] = {}
        for refs in self.files.values():
            self.classes.update(refs.classes)
        methods: dict[str, list[str]] = {}
        for ci in self.classes.values():
            for name, ids in ci.methods.items():
                methods.setdefault(name, []).append(ids[-1])
        self.methods_by_name = {k: sorted(v) for k, v in methods.items()}
        self._bases: dict[str, list[str]] = {}
        self._subclasses: dict[str, list[str]] | None = None
        self.new_nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []

    # ------------------------------------------------------------------ modules

    def mod_file(self, root: str, parts: tuple[str, ...]) -> str | None:
        prefix = f"{root}/" if root else ""
        base = "/".join(parts)
        cands = [f"{prefix}{base}.py", f"{prefix}{base}/__init__.py"] if parts else [f"{prefix}__init__.py"]
        return next((c for c in cands if c in self.known), None)

    def is_pkg(self, root: str, parts: tuple[str, ...]) -> bool:
        if self.mod_file(root, parts):
            return True
        path = "/".join(((root,) if root else ()) + parts)
        return bool(path) and path in self.dirs

    def roots_for(self, rel: str) -> list[str]:
        """Import roots in priority order: script dir (if not a package), project root, src/."""
        d = posixpath.dirname(rel)
        roots = [d] if d and f"{d}/__init__.py" not in self.known else []
        for r in ("", "src"):
            if r not in roots:
                roots.append(r)
        return roots

    def resolve_module(self, rel: str, module: str, level: int) -> tuple:
        parts = tuple(module.split(".")) if module else ()
        if level:
            dparts = tuple(posixpath.dirname(rel).split("/")) if posixpath.dirname(rel) else ()
            up = level - 1
            if up > len(dparts):
                return ("unres", "." * level + module)
            full = dparts[: len(dparts) - up] + parts
            if self.is_pkg("", full) or not full:
                return ("mod", "", full)
            return ("unres", ".".join(full) or "." * level)
        for root in self.roots_for(rel):
            if self.is_pkg(root, parts[:1]):
                return ("mod", root, parts)
        return ("ext", module)

    # ------------------------------------------------------------------ lookup

    def lookup(self, rel: str, scope_id: int, name: str, depth: int = 0) -> tuple[tuple, str | None]:
        refs = self.files[rel]
        scope: Scope | None = refs.scopes[scope_id]
        if name in scope.globals:
            scope = refs.scopes[0]
        first = True
        while scope is not None:
            if (first or scope.kind != "class") and name in scope.bindings:
                return self.bindings_val(rel, scope, scope.bindings[name], depth)
            first = False
            scope = refs.scopes[scope.parent] if scope.parent is not None else None
        module_scope = refs.scopes[0]
        for module, level in module_scope.stars:
            m = self.resolve_module(rel, module, level)
            if m[0] == "mod":
                f = self.mod_file(m[1], m[2])
                if f and f != rel and self.top_binds(f, name):
                    return self.module_symbol(f, name, depth + 1)
        if name in BUILTINS:
            return ("ext", f"builtins.{name}"), None
        return UNKNOWN, ("star_import" if module_scope.stars else "unbound_name")

    def bindings_val(self, rel: str, scope: Scope, blist: list[tuple], depth: int) -> tuple[tuple, str | None]:
        if depth > MAX_DEPTH:
            return UNKNOWN, "resolution_depth"
        unique = list(dict.fromkeys(blist))
        results = [self.binding_val(rel, scope, b, depth + 1) for b in unique]
        if len(results) == 1:
            return results[0]
        vals = tuple(dict.fromkeys(v for v, _ in results))
        if len(vals) == 1:
            return vals[0], next((r for _, r in results if r), None)
        return ("amb", vals), "ambiguous_binding"

    def binding_val(self, rel: str, scope: Scope, b: tuple, depth: int) -> tuple[tuple, str | None]:
        kind = b[0]
        if kind == "def":
            return ("node", b[1]), None
        if kind == "import":
            _, module, level, name = b
            m = self.resolve_module(rel, module, level)
            return (m, None) if name is None else self.member(m, [name], depth)
        if kind == "alias":
            return self.lookup(rel, scope.id, b[1], depth + 1)
        if kind == "assign_call":
            v, _ = self.callee_val(rel, scope.id, b[1], depth + 1)
            if v[0] == "node" and self.kind_of(v[1]) == "class":
                return ("inst", v[1]), "receiver_type_from_assignment"
            return UNKNOWN, "local_value"
        if kind == "dispatch":
            ids = []
            for name in b[1]:
                v, _ = self.lookup(rel, scope.id, name, depth + 1)
                if v[0] == "node":
                    ids.append(v[1])
            return (("dispatch", tuple(dict.fromkeys(ids))), "dispatch_table") if ids else (UNKNOWN, "local_value")
        return UNKNOWN, "local_value"

    def callee_val(self, rel: str, scope_id: int, callee: tuple, depth: int) -> tuple[tuple, str | None]:
        if callee[0] == "name":
            return self.lookup(rel, scope_id, callee[1], depth)
        if callee[0] == "attr":
            v, r = self.lookup(rel, scope_id, callee[1], depth)
            v, r2 = self.member(v, callee[2], depth)
            return v, r or r2
        return UNKNOWN, "dynamic_callee"

    def module_symbol(self, rel: str, name: str, depth: int) -> tuple[tuple, str | None]:
        refs = self.files.get(rel)
        if refs is None or depth > MAX_DEPTH:
            return UNKNOWN, "attribute_not_found"
        top = refs.scopes[0]
        if name in top.bindings:
            return self.bindings_val(rel, top, top.bindings[name], depth + 1)
        for module, level in top.stars:
            m = self.resolve_module(rel, module, level)
            if m[0] == "mod":
                f = self.mod_file(m[1], m[2])
                if f and f != rel and self.top_binds(f, name):
                    return self.module_symbol(f, name, depth + 1)
        return UNKNOWN, "attribute_not_found"

    def top_binds(self, rel: str, name: str) -> bool:
        refs = self.files.get(rel)
        return refs is not None and name in refs.scopes[0].bindings

    def member(self, val: tuple, attrs: list[str], depth: int) -> tuple[tuple, str | None]:
        v, reason = val, None
        for a in attrs:
            k = v[0]
            if k == "mod":
                root, parts = v[1], v[2]
                f = self.mod_file(root, parts)
                if f and self.top_binds(f, a):
                    v, r = self.module_symbol(f, a, depth + 1)
                elif self.is_pkg(root, parts + (a,)):
                    v, r = ("mod", root, parts + (a,)), None
                else:
                    v, r = UNKNOWN, "attribute_not_found"
            elif k == "ext":
                v, r = ("ext", f"{v[1]}.{a}"), None
            elif k == "unres":
                v, r = ("unres", f"{v[1]}.{a}"), None
            elif k == "node" and self.kind_of(v[1]) == "class":
                m = self.find_method(v[1], a)
                v, r = (("node", m), None) if m else (UNKNOWN, "attribute_not_found")
            elif k == "inst":
                m = self.find_method(v[1], a)
                v, r = (("node", m), "receiver_type_from_assignment") if m else (UNKNOWN, "attribute_not_found")
            elif k == "amb":
                subs = tuple(dict.fromkeys(self.member(s, [a], depth + 1)[0] for s in v[1]))
                v, r = ("amb", subs), "ambiguous_binding"
            else:
                v, r = UNKNOWN, reason or "unknown_receiver"
            reason = reason or r
        return v, reason

    # ------------------------------------------------------------------ classes

    def kind_of(self, node_id: str) -> str | None:
        n = self.graph.nodes.get(node_id)
        return n.kind if n else None

    def class_bases(self, cls: str) -> list[str]:
        if cls in self._bases:
            return self._bases[cls]
        self._bases[cls] = []  # cycle guard
        ci = self.classes[cls]
        out: list[str] = []
        for chain in ci.bases:
            if not chain:
                continue
            v, _ = self.lookup(ci.rel, ci.scope, chain[0])
            v, _ = self.member(v, chain[1:], 0)
            if v[0] == "node" and self.kind_of(v[1]) == "class" and v[1] != cls:
                out.append(v[1])
        self._bases[cls] = out
        return out

    def find_method(self, cls: str, name: str, seen: frozenset = frozenset()) -> str | None:
        if cls in seen or cls not in self.classes:
            return None
        ci = self.classes[cls]
        if name in ci.methods:
            return ci.methods[name][-1]  # last definition wins, as at runtime
        for base in self.class_bases(cls):
            found = self.find_method(base, name, seen | {cls})
            if found:
                return found
        return None

    def subclasses(self, cls: str) -> list[str]:
        if self._subclasses is None:
            direct: dict[str, list[str]] = {}
            for c in sorted(self.classes):
                for b in self.class_bases(c):
                    direct.setdefault(b, []).append(c)
            self._subclasses = direct
        out, stack, seen = [], list(self._subclasses.get(cls, [])), {cls}
        while stack:
            c = stack.pop()
            if c in seen:
                continue
            seen.add(c)
            out.append(c)
            stack.extend(self._subclasses.get(c, []))
        return sorted(out)

    # ------------------------------------------------------------------ calls

    def method_scope(self, refs: FileRefs, scope_id: int, owner: str) -> Scope | None:
        """Nearest enclosing method scope (through lambdas/comprehensions of the same owner)."""
        s: Scope | None = refs.scopes[scope_id]
        while s is not None and s.kind == "function":
            if s.self_name is not None and s.owner == owner:
                return s
            if s.owner != owner:
                return None
            s = refs.scopes[s.parent] if s.parent is not None else None
        return None

    def by_name(self, attr: str, reason: str) -> list[tuple[str, str | None]]:
        cands = self.methods_by_name.get(attr, [])
        if 1 <= len(cands) <= MAX_CANDIDATES:
            return [(c, "name_match") for c in cands]
        return [(self.ext(f"<unresolved>.{attr}"), reason)]

    def targets(self, v: tuple, reason: str | None, name: str, is_attr: bool) -> list[tuple[str, str | None]]:
        k = v[0]
        if k == "node":
            return [(v[1], reason)]
        if k == "ext":
            return [(self.ext(v[1]), reason)]
        if k == "unres":
            return [(self.ext(v[1], unresolved=True), reason or "unresolved_import")]
        if k == "amb":
            out: list[tuple[str, str | None]] = []
            for sub in v[1]:
                for tid, _ in self.targets(sub, "ambiguous_binding", name, is_attr):
                    out.append((tid, "ambiguous_binding"))
            return list(dict.fromkeys(out))
        if is_attr:
            return self.by_name(name, reason or "unknown_receiver")
        return [(self.ext(f"<unresolved>.{name}"), reason or "unbound_name")]

    def self_call(self, cls: str, attr: str) -> list[tuple[str, str | None]]:
        found = self.find_method(cls, attr)
        if not found:
            return self.by_name(attr, "attribute_not_found")
        overrides = [
            s_methods[-1]
            for sub in self.subclasses(cls)
            if (s_methods := self.classes[sub].methods.get(attr))
        ]
        if not overrides:
            return [(found, None)]
        return [(t, "overridable_method") for t in dict.fromkeys([found, *overrides])]

    def resolve_call(self, rel: str, call: CallRef) -> list[tuple[str, str | None]]:
        refs = self.files[rel]
        c = call.callee
        k = c[0]
        if k == "name":
            v, r = self.lookup(rel, call.scope, c[1])
            return self.targets(v, r, c[1], is_attr=False)
        if k in ("attr", "reflect"):
            base, attrs = c[1], c[2]
            if base is None:
                return self.by_name(attrs[-1], "reflection")
            ms = self.method_scope(refs, call.scope, call.owner)
            if ms is not None and base == ms.self_name and ms.cls:
                if len(attrs) == 1:
                    out = self.self_call(ms.cls, attrs[0])
                else:
                    out = self.by_name(attrs[-1], "unknown_receiver")
            else:
                v, r = self.lookup(rel, call.scope, base)
                v, r2 = self.member(v, attrs, 0)
                out = self.targets(v, r or r2, attrs[-1], is_attr=True)
            if k == "reflect":
                out = [(t, r or "reflection") for t, r in out]
            return out
        if k == "super":
            ms = self.method_scope(refs, call.scope, call.owner)
            if ms is not None and ms.cls:
                bases = self.class_bases(ms.cls)
                for b in bases:
                    found = self.find_method(b, c[1])
                    if found:
                        n_bases = len(self.classes[ms.cls].bases)
                        return [(found, None if n_bases == 1 and len(bases) == 1 else "super_multiple_bases")]
            return self.by_name(c[1], "unknown_receiver")
        if k == "recv":
            return self.by_name(c[1], "unknown_receiver")
        if k == "subscript":
            v, _ = self.lookup(rel, call.scope, c[1])
            if v[0] == "dispatch":
                return [(t, "dispatch_table") for t in v[1]]
        return [(self.ext("<dynamic>", unresolved=True), "dynamic_callee")]

    # ------------------------------------------------------------------ output

    def ext(self, qname: str, unresolved: bool = False) -> str:
        nid = external_id(LANG, qname)
        if nid not in self.graph.nodes and nid not in self.new_nodes:
            top = qname.split(".")[0]
            if unresolved or qname.startswith("<"):
                cat = "unresolved"
            elif top == "builtins":
                cat = "builtin"
            elif top in STDLIB:
                cat = "stdlib"
            else:
                cat = "third_party"
            self.new_nodes[nid] = Node(nid, "external", LANG, qname, None, None, None, False, {"category": cat})
        return nid

    def emit(self, src: str, dst: str, kind: str, reason: str | None, site: Site, callee: str | None = None,
             extra: dict | None = None) -> None:
        meta = dict(extra or {})
        if reason is not None:
            meta["reason"] = reason
            if callee:
                meta["callee"] = callee
        prov = "static" if reason is None else "inferred"
        if prov == "static" and dst not in self.graph.nodes and dst not in self.new_nodes:
            raise AssertionError(f"static edge to missing node {dst}")  # invariant: never happens
        self.edges.append(Edge(src, dst, kind, prov, site, meta))

    def import_target(self, rel: str, module: str, level: int, name: str | None) -> tuple[str, str | None] | None:
        m = self.resolve_module(rel, module, level)
        if name is not None and name != "*" and m[0] == "mod":
            sub = ("mod", m[1], m[2] + (name,))
            if self.mod_file(sub[1], sub[2]):
                m = sub
        if m[0] == "mod":
            f = self.mod_file(m[1], m[2])
            return (make_id(LANG, f), None) if f else None  # namespace dir: no file node
        if m[0] == "ext":
            return self.ext(m[1]), None
        return self.ext(m[1], unresolved=True), "unresolved_import"

    def binding_scope(self, rel: str, scope_id: int, name: str) -> Scope | None:
        """The scope whose binding ``name`` refers to from ``scope_id`` (same walk as ``lookup``)."""
        refs = self.files[rel]
        scope: Scope | None = refs.scopes[scope_id]
        if name in scope.globals:
            scope = refs.scopes[0]
        first = True
        while scope is not None:
            if (first or scope.kind != "class") and name in scope.bindings:
                return scope
            first = False
            scope = refs.scopes[scope.parent] if scope.parent is not None else None
        return None

    def reads(self, rel: str, refs: FileRefs, import_targets: dict) -> None:
        """``reads`` edges: function -> module variable, or function -> what a module-level import binds.

        A module variable is an owner too: its defining statement's reads become variable -> import /
        variable edges (``mcp = FastMCP(...)`` reads the ``FastMCP`` import). One edge per
        (owner, target, import line), at the first reference.
        """
        found: dict[tuple, tuple[int, str | None, dict]] = {}
        for ref in refs.names:
            if self.kind_of(ref.owner) not in ("function", "variable"):
                continue
            scope = self.binding_scope(rel, ref.scope, ref.name)
            if scope is None or scope.id != 0:
                continue  # local, enclosing function, builtin or unbound
            if any(b[0] == "def" for b in scope.bindings[ref.name]):
                continue  # a function/class of this module: calls edges cover it
            lines = refs.import_binds.get(ref.name)
            if lines:
                for line in lines:
                    hit = import_targets.get((line, ref.name))
                    if hit is None:
                        continue
                    target, reason, imported = hit
                    if imported and self.kind_of(target) == "file":
                        var = make_id(LANG, self.graph.nodes[target].file, imported)
                        if self.kind_of(var) == "variable":
                            target, reason = var, None
                    key = (ref.owner, target, line)
                    if key not in found or ref.line < found[key][0]:
                        found[key] = (ref.line, reason, {"via": "import", "import_line": line})
            else:
                var = make_id(LANG, rel, ref.name)
                if var != ref.owner and self.kind_of(var) == "variable":
                    key = (ref.owner, var, 0)
                    if key not in found or ref.line < found[key][0]:
                        found[key] = (ref.line, None, {"via": "module_variable"})
        for (owner, target, _), (line, reason, extra) in sorted(found.items()):
            self.emit(owner, target, "reads", reason, Site(rel, line), None, extra)

    def run(self) -> Resolution:
        for rel in sorted(self.files):
            refs = self.files[rel]
            file_id = make_id(LANG, rel)
            import_targets: dict[tuple[int, str], tuple[str, str | None, str | None]] = {}
            for imp in refs.imports:
                site = Site(rel, imp.line)
                extra = {"end_line": imp.end_line} if imp.end_line > imp.line else None
                aliases = imp.aliases or [None] * len(imp.names)
                for name, alias in zip(imp.names, aliases):
                    t = self.import_target(rel, imp.module, imp.level, name)
                    if t is not None:
                        self.emit(file_id, t[0], "imports", t[1], site, "." * imp.level + imp.module, extra)
                        if alias is not None:
                            import_targets.setdefault((imp.line, alias), (t[0], t[1], name))
            for call in refs.calls:
                site = Site(rel, call.line)
                for target, reason in self.resolve_call(rel, call):
                    self.emit(call.owner, target, "calls", reason, site, call.text)
            self.reads(rel, refs, import_targets)
        return Resolution(nodes=[self.new_nodes[k] for k in sorted(self.new_nodes)], edges=self.edges)
