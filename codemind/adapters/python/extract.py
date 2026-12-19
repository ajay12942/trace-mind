"""Per-file extraction for Python: definitions, scopes, bindings, calls, imports.

Built on tree-sitter (the same parser stack as trace-mind's original
``tracemind.parser``). Source is only ever *parsed*, never imported or run.

The output of one file is a ``FileRefs`` record that ``resolve.py`` consumes.
Callee expressions are reduced to small tuples:

    ("name", "f")                       f(...)
    ("attr", "a", ("b", "c"))           a.b.c(...)
    ("reflect", "a" | None, ("m",))     getattr(a, "m")(...)
    ("super", "m")                      super().m(...)
    ("recv", "m")                       <expr>.m(...) with a non-name receiver
    ("subscript", "table")              table[k](...)
    ("dynamic",)                        anything else
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from tree_sitter import Node as TSNode
from tree_sitter import Parser
from tree_sitter_language_pack import get_language

from codemind.adapters.base import ParsedFile, SourceFile
from codemind.core.ir.model import Edge, Node, Position, Range, Site, make_id

LANG = "python"

_COMPREHENSIONS = {"list_comprehension", "set_comprehension", "dictionary_comprehension", "generator_expression"}
_PATTERN_CONTAINERS = {
    "pattern_list", "tuple_pattern", "list_pattern", "tuple", "list",
    "parenthesized_expression", "list_splat_pattern", "expression_list",
}


@lru_cache(maxsize=1)
def _parser() -> Parser:
    return Parser(get_language("python"))


# --------------------------------------------------------------------------- records


@dataclass
class Scope:
    id: int
    kind: str  # "module" | "class" | "function"
    owner: str  # node id calls in this scope are attributed to
    parent: int | None
    bindings: dict[str, list[tuple]] = field(default_factory=dict)
    globals: set[str] = field(default_factory=set)
    nonlocals: set[str] = field(default_factory=set)
    self_name: str | None = None  # first parameter of a method
    cls: str | None = None  # class node id for methods
    stars: list[tuple[str, int]] = field(default_factory=list)  # from m import *


@dataclass
class CallRef:
    scope: int
    owner: str
    callee: tuple
    text: str
    line: int


@dataclass
class ImportRef:
    line: int
    module: str
    level: int
    names: list[str | None]  # None: plain "import module"
    aliases: list[str | None] = field(default_factory=list)  # name bound per entry of ``names`` (None for "*")
    end_line: int = 0  # last line of the statement (multi-line "from x import (...)")


@dataclass
class NameRef:
    """A name loaded (read) by code owned by ``owner``; resolved into ``reads`` edges."""

    scope: int
    owner: str
    name: str
    line: int


@dataclass
class ClassInfo:
    id: str
    rel: str
    scope: int  # scope the class statement lives in (for base lookup)
    bases: list[list[str] | None]  # name chains; None = not a plain name
    methods: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class FileRefs:
    rel: str
    scopes: list[Scope]
    calls: list[CallRef]
    imports: list[ImportRef]
    classes: dict[str, ClassInfo]
    names: list[NameRef] = field(default_factory=list)
    import_binds: dict[str, list[int]] = field(default_factory=dict)  # module-scope name -> import lines


# --------------------------------------------------------------------------- helpers


class _Columns:
    """Convert tree-sitter byte columns to Unicode code-point columns."""

    def __init__(self, src: bytes):
        self.src = src
        self.starts = [0]
        for i, b in enumerate(src):
            if b == 0x0A:
                self.starts.append(i + 1)

    def pos(self, point) -> Position:
        row, col = point[0], point[1]
        start = self.starts[row] if row < len(self.starts) else len(self.src)
        chunk = self.src[start : start + col]
        chars = col if chunk.isascii() else len(chunk.decode("utf-8", errors="replace"))
        return Position(row + 1, chars)

    def range(self, node: TSNode) -> Range:
        return Range(self.pos(node.start_point), self.pos(node.end_point))


def _text(node: TSNode | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.text is not None else ""


def _text_no_comments(node: TSNode) -> str:
    """Node text with comments removed and whitespace normalised."""
    src = node.text or b""
    base = node.start_byte
    cuts: list[tuple[int, int]] = []
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type == "comment":
            cuts.append((n.start_byte - base, n.end_byte - base))
        else:
            stack.extend(n.children)
    out, last = [], 0
    for a, b in sorted(cuts):
        out.append(src[last:a])
        last = b
    out.append(src[last:])
    s = b"".join(out).decode("utf-8", errors="replace")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"([(\[{])\s+", r"\1", s)
    return re.sub(r"\s+([)\]}])", r"\1", s)


def _name_chain(node: TSNode | None) -> list[str] | None:
    """``a.b.c`` -> ['a', 'b', 'c']; anything that is not a pure name chain -> None."""
    if node is None:
        return None
    if node.type == "identifier":
        return [_text(node)]
    if node.type == "attribute":
        base = _name_chain(node.child_by_field_name("object"))
        attr = node.child_by_field_name("attribute")
        if base is not None and attr is not None:
            return base + [_text(attr)]
    return None


def _string_literal(node: TSNode | None) -> str | None:
    """Return the value of a plain (non-f, non-concatenated) string literal."""
    if node is None or node.type != "string":
        return None
    parts = [c for c in node.children if c.type not in ("string_start", "string_end")]
    if any(c.type != "string_content" for c in parts):
        return None
    start = _text(node.children[0]) if node.children else ""
    if any(ch in start.lower() for ch in "fb"):
        return None
    return "".join(_text(c) for c in parts)


def callee_of(call: TSNode) -> tuple:
    fn = call.child_by_field_name("function")
    if fn is None:
        return ("dynamic",)
    if fn.type == "identifier":
        return ("name", _text(fn))
    if fn.type == "attribute":
        attr = _text(fn.child_by_field_name("attribute"))
        obj = fn.child_by_field_name("object")
        chain = _name_chain(obj)
        if chain:
            return ("attr", chain[0], tuple(chain[1:]) + (attr,))
        if obj is not None and obj.type == "call":
            inner = obj.child_by_field_name("function")
            if inner is not None and inner.type == "identifier" and _text(inner) == "super":
                return ("super", attr)
        return ("recv", attr)
    if fn.type == "call":
        inner = fn.child_by_field_name("function")
        if inner is not None and inner.type == "identifier" and _text(inner) == "getattr":
            args = [a for a in (fn.child_by_field_name("arguments") or fn).named_children if a.type != "comment"]
            if len(args) >= 2:
                lit = _string_literal(args[1])
                if lit and lit.isidentifier():
                    chain = _name_chain(args[0])
                    base = chain[0] if chain and len(chain) == 1 else None
                    return ("reflect", base, (lit,))
    if fn.type == "subscript":
        value = fn.child_by_field_name("value")
        if value is not None and value.type == "identifier":
            return ("subscript", _text(value))
    return ("dynamic",)


def _target_names(node: TSNode | None) -> list[str]:
    """Identifiers bound by an assignment target (attributes/subscripts bind nothing)."""
    if node is None:
        return []
    if node.type == "identifier":
        return [_text(node)]
    if node.type in _PATTERN_CONTAINERS:
        out: list[str] = []
        for c in node.named_children:
            out.extend(_target_names(c))
        return out
    return []


def _param_names(params: TSNode | None) -> list[str]:
    if params is None:
        return []
    names: list[str] = []
    for p in params.named_children:
        if p.type == "identifier":
            names.append(_text(p))
        elif p.type in ("typed_parameter", "list_splat_pattern", "dictionary_splat_pattern"):
            ident = next((c for c in p.named_children if c.type == "identifier"), None)
            if ident is None:  # typed *args / **kwargs
                inner = next((c for c in p.named_children if c.type.endswith("splat_pattern")), None)
                ident = next((c for c in inner.named_children if c.type == "identifier"), None) if inner else None
            if ident is not None:
                names.append(_text(ident))
        elif p.type in ("default_parameter", "typed_default_parameter"):
            ident = p.child_by_field_name("name")
            if ident is not None:
                names.append(_text(ident))
    return names


def _value_binding(right: TSNode | None) -> tuple:
    """Classify the value assigned to a single name."""
    if right is None:
        return ("local",)
    if right.type == "call":
        return ("assign_call", callee_of(right))
    if right.type == "identifier":
        return ("alias", _text(right))
    if right.type == "dictionary":
        values = [p.child_by_field_name("value") for p in right.named_children if p.type == "pair"]
        if values and all(v is not None and v.type == "identifier" for v in values):
            return ("dispatch", tuple(_text(v) for v in values))
    if right.type in ("list", "tuple"):
        elems = [e for e in right.named_children if e.type != "comment"]
        if elems and all(e.type == "identifier" for e in elems):
            return ("dispatch", tuple(_text(e) for e in elems))
    return ("local",)


_MAIN_CHECKS = {'__name__=="__main__"', "__name__=='__main__'", '"__main__"==__name__', "'__main__'==__name__"}


def _same(a: TSNode | None, b: TSNode) -> bool:
    return a is not None and (a.start_byte, a.end_byte, a.type) == (b.start_byte, b.end_byte, b.type)


_NOT_LOAD_PARENTS = {
    "parameters", "lambda_parameters", "typed_parameter", "list_splat_pattern", "dictionary_splat_pattern",
    "global_statement", "nonlocal_statement", "dotted_name", "aliased_import", "import_statement",
    "import_from_statement", "import_prefix", "as_pattern_target", "keyword_pattern",
}


def is_load(n: TSNode) -> bool:
    """True if identifier ``n`` reads a name (not a store, a parameter, an attribute or keyword name)."""
    p = n.parent
    if p is None:
        return False
    pt = p.type
    if pt == "attribute":
        return not _same(p.child_by_field_name("attribute"), n)
    if pt == "keyword_argument":
        return not _same(p.child_by_field_name("name"), n)
    if pt in ("function_definition", "class_definition", "default_parameter", "typed_default_parameter"):
        return not _same(p.child_by_field_name("name"), n)
    if pt in _NOT_LOAD_PARENTS:
        return False
    child = n
    while p is not None and p.type in _PATTERN_CONTAINERS:
        child, p = p, p.parent
    if p is None:
        return True
    if p.type in ("assignment", "for_statement", "for_in_clause"):
        return not _same(p.child_by_field_name("left"), child)
    if p.type == "named_expression":
        return not _same(p.child_by_field_name("name"), child)
    if p.type == "as_pattern":
        return not _same(p.child_by_field_name("alias"), child)
    return True


def _statement_of(n: TSNode) -> TSNode:
    """The whole statement an assignment belongs to (``A = B = 1`` -> the outer statement)."""
    s = n
    while s.parent is not None and s.parent.type == "assignment":
        s = s.parent
    return s.parent if s.parent is not None and s.parent.type == "expression_statement" else s


def _is_main_check(cond: TSNode | None) -> bool:
    return cond is not None and re.sub(r"\s", "", _text(cond)) in _MAIN_CHECKS


def module_name(rel: str) -> str:
    parts = rel[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


# --------------------------------------------------------------------------- extraction


@dataclass(frozen=True)
class _Ctx:
    scope: int
    owner: str
    prefix: str  # qualified-name prefix for definitions in this context


class _Extractor:
    def __init__(self, file: SourceFile, src: bytes):
        self.file = file
        self.rel = file.rel_path
        self.src = src
        self.cols = _Columns(src)
        self.file_id = make_id(LANG, self.rel)
        self.nodes: list[Node] = []
        self.edges: list[Edge] = []
        self.scopes: list[Scope] = []
        self.calls: list[CallRef] = []
        self.imports: list[ImportRef] = []
        self.classes: dict[str, ClassInfo] = {}
        self.qual_seen: dict[str, int] = {}
        self.file_meta: dict = {"module": module_name(self.rel)}
        self.names: list[NameRef] = []
        self.import_binds: dict[str, list[int]] = {}
        self.module_assigns: dict[str, list[TSNode]] = {}  # name -> module-level assignment statements

    # -- scopes / bindings

    def new_scope(self, kind: str, owner: str, parent: int | None, **kw) -> int:
        sid = len(self.scopes)
        self.scopes.append(Scope(sid, kind, owner, parent, **kw))
        return sid

    def bind(self, scope_id: int, name: str, binding: tuple) -> None:
        scope = self.scopes[scope_id]
        if name in scope.nonlocals:
            return  # binds in an enclosing function; lookup falls through to it
        if name in scope.globals:
            scope = self.scopes[0]
        scope.bindings.setdefault(name, []).append(binding)

    def unique_qual(self, qual: str) -> str:
        n = self.qual_seen.get(qual, 0) + 1
        self.qual_seen[qual] = n
        return qual if n == 1 else f"{qual}#{n}"

    # -- main walk (iterative, source order)

    def run(self, root: TSNode) -> None:
        self.new_scope("module", self.file_id, None)
        stack: list[tuple[TSNode, _Ctx]] = []

        def push(children, ctx):
            for c in reversed(children):
                stack.append((c, ctx))

        push(root.named_children, _Ctx(0, self.file_id, ""))
        while stack:
            n, ctx = stack.pop()
            t = n.type
            if t == "function_definition":
                self.on_function(n, ctx, push)
            elif t == "class_definition":
                self.on_class(n, ctx, push)
            elif t == "lambda":
                sid = self.new_scope("function", ctx.owner, ctx.scope)
                for name in _param_names(n.child_by_field_name("parameters")):
                    self.bind(sid, name, ("local",))
                body = n.child_by_field_name("body")
                if body is not None:
                    push([body], _Ctx(sid, ctx.owner, ctx.prefix))
            elif t in _COMPREHENSIONS:
                sid = self.new_scope("function", ctx.owner, ctx.scope)
                for clause in n.named_children:
                    if clause.type == "for_in_clause":
                        for name in _target_names(clause.child_by_field_name("left")):
                            self.bind(sid, name, ("local",))
                push(n.named_children, _Ctx(sid, ctx.owner, ctx.prefix))
            elif t == "call":
                fn = n.child_by_field_name("function")
                text = re.sub(r"\s+", "", _text(fn))[:120]
                self.calls.append(CallRef(ctx.scope, ctx.owner, callee_of(n), text, n.start_point[0] + 1))
                push(n.named_children, ctx)
            elif t == "identifier":
                if ctx.owner != self.file_id and is_load(n):
                    self.names.append(NameRef(ctx.scope, ctx.owner, _text(n), n.start_point[0] + 1))
            elif t == "assignment":
                left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
                names = _target_names(left)
                if len(names) == 1 and left is not None and left.type == "identifier":
                    self.bind(ctx.scope, names[0], _value_binding(right))
                    if ctx.scope == 0 and right is not None:
                        self.module_assigns.setdefault(names[0], []).append(_statement_of(n))
                else:
                    for name in names:
                        self.bind(ctx.scope, name, ("local",))
                push(n.named_children, ctx)
            elif t in ("augmented_assignment", "for_statement"):
                for name in _target_names(n.child_by_field_name("left")):
                    self.bind(ctx.scope, name, ("local",))
                push(n.named_children, ctx)
            elif t == "as_pattern":
                for name in _target_names(n.child_by_field_name("alias")):
                    self.bind(ctx.scope, name, ("local",))
                for c in n.named_children:
                    if c.type == "as_pattern_target":
                        for name in _target_names(c.named_children[0] if c.named_children else None):
                            self.bind(ctx.scope, name, ("local",))
                push(n.named_children, ctx)
            elif t == "named_expression":
                for name in _target_names(n.child_by_field_name("name")):
                    self.bind(ctx.scope, name, ("local",))
                push(n.named_children, ctx)
            elif t == "global_statement":
                self.scopes[ctx.scope].globals.update(_text(c) for c in n.named_children if c.type == "identifier")
            elif t == "nonlocal_statement":
                self.scopes[ctx.scope].nonlocals.update(_text(c) for c in n.named_children if c.type == "identifier")
            elif t == "import_statement":
                self.on_import(n, ctx)
            elif t == "import_from_statement":
                self.on_import_from(n, ctx)
            elif t == "if_statement":
                if ctx.scope == 0 and _is_main_check(n.child_by_field_name("condition")):
                    self.file_meta["main_block_line"] = n.start_point[0] + 1
                push(n.named_children, ctx)
            else:
                push(n.named_children, ctx)

    @staticmethod
    def _annotations(param: TSNode) -> list[TSNode]:
        return [c for c in param.named_children if c.type == "type"]

    def _collect_loads(self, node: TSNode, scope: int, owner: str) -> None:
        stack = [node]
        while stack:
            x = stack.pop()
            if x.type == "identifier":
                if is_load(x):
                    self.names.append(NameRef(scope, owner, _text(x), x.start_point[0] + 1))
            else:
                stack.extend(x.children)

    def _decorators(self, n: TSNode) -> tuple[TSNode, list[str]]:
        p = n.parent
        if p is not None and p.type == "decorated_definition":
            decs = [_text_no_comments(d)[1:].strip() for d in p.named_children if d.type == "decorator"]
            return p, decs
        return n, []

    def _add_def(self, n: TSNode, ctx: _Ctx, kind: str, name: str, signature: str, meta: dict) -> tuple[str, str]:
        qual = self.unique_qual(ctx.prefix + name)
        nid = make_id(LANG, self.rel, qual)
        span, decs = self._decorators(n)
        if decs:
            meta["decorators"] = decs
        rng = self.cols.range(span)
        self.nodes.append(Node(nid, kind, LANG, name, self.rel, rng, signature, False, meta))
        self.edges.append(Edge(ctx.owner, nid, "contains", "static", Site(self.rel, rng.start.line)))
        self.bind(ctx.scope, name, ("def", nid))
        return nid, qual

    def on_function(self, n: TSNode, ctx: _Ctx, push) -> None:
        name = _text(n.child_by_field_name("name"))
        params = n.child_by_field_name("parameters")
        ret = n.child_by_field_name("return_type")
        is_async = bool(n.children) and n.children[0].type == "async"
        sig = ("async " if is_async else "") + "def " + name + (_text_no_comments(params) if params else "()")
        if ret is not None:
            sig += " -> " + _text_no_comments(ret)
        meta: dict = {"async": True} if is_async else {}
        nid, qual = self._add_def(n, ctx, "function", name, sig, meta)

        outer = self.scopes[ctx.scope]
        decs = meta.get("decorators", [])
        self_name = cls = None
        if outer.kind == "class":
            self.classes[outer.owner].methods.setdefault(name, []).append(nid)
            names = _param_names(params)
            if names and "staticmethod" not in decs:
                self_name, cls = names[0], outer.owner
        sid = self.new_scope("function", nid, ctx.scope, self_name=self_name, cls=cls)
        for p in _param_names(params):
            self.bind(sid, p, ("local",))
        # Decorators and annotations are part of the function's source: names they read belong to it.
        span, _ = self._decorators(n)
        heads = [d for d in span.named_children if d.type == "decorator"] if span is not n else []
        heads += [a for p in (params.named_children if params else []) for a in self._annotations(p)]
        if ret is not None:
            heads.append(ret)
        for h in heads:
            self._collect_loads(h, ctx.scope, nid)
        body = n.child_by_field_name("body")
        if body is not None:
            push([body], _Ctx(sid, nid, qual + ".<locals>."))
        if params is not None:  # default values are evaluated in the enclosing scope
            push([params], ctx)

    def on_class(self, n: TSNode, ctx: _Ctx, push) -> None:
        name = _text(n.child_by_field_name("name"))
        supers = n.child_by_field_name("superclasses")
        sig = "class " + name + (_text_no_comments(supers) if supers is not None else "")
        base_nodes = [c for c in supers.named_children if c.type not in ("keyword_argument", "comment")] if supers else []
        meta: dict = {"bases": [_text_no_comments(b) for b in base_nodes]} if base_nodes else {}
        nid, qual = self._add_def(n, ctx, "class", name, sig, meta)
        self.classes[nid] = ClassInfo(nid, self.rel, ctx.scope, [_name_chain(b) for b in base_nodes])
        sid = self.new_scope("class", nid, ctx.scope)
        body = n.child_by_field_name("body")
        if body is not None:
            push([body], _Ctx(sid, nid, qual + "."))
        if supers is not None:
            push([supers], ctx)

    def _bound_by_import(self, ctx: _Ctx, name: str, line: int) -> None:
        if ctx.scope == 0:
            lines = self.import_binds.setdefault(name, [])
            if line not in lines:
                lines.append(line)

    def on_import(self, n: TSNode, ctx: _Ctx) -> None:
        line, end = n.start_point[0] + 1, n.end_point[0] + 1
        for c in n.children_by_field_name("name"):
            if c.type == "aliased_import":
                dotted = _text(c.child_by_field_name("name"))
                bound = _text(c.child_by_field_name("alias"))
                self.bind(ctx.scope, bound, ("import", dotted, 0, None))
            else:
                dotted = _text(c)
                bound = dotted.split(".")[0]
                self.bind(ctx.scope, bound, ("import", bound, 0, None))
            self._bound_by_import(ctx, bound, line)
            self.imports.append(ImportRef(line, dotted, 0, [None], [bound], end))

    def on_import_from(self, n: TSNode, ctx: _Ctx) -> None:
        line = n.start_point[0] + 1
        mod_node = n.child_by_field_name("module_name")
        level, module = 0, _text(mod_node)
        if mod_node is not None and mod_node.type == "relative_import":
            prefix = next((c for c in mod_node.children if c.type == "import_prefix"), None)
            dotted = next((c for c in mod_node.children if c.type == "dotted_name"), None)
            level, module = len(_text(prefix)), _text(dotted)
        names: list[str | None] = []
        aliases: list[str | None] = []
        if any(c.type == "wildcard_import" for c in n.children):
            self.scopes[ctx.scope].stars.append((module, level))
            names.append("*")
            aliases.append(None)
        for c in n.children_by_field_name("name"):
            if c.type == "aliased_import":
                name, alias = _text(c.child_by_field_name("name")), _text(c.child_by_field_name("alias"))
            else:
                name = alias = _text(c)
            self.bind(ctx.scope, alias, ("import", module, level, name))
            self._bound_by_import(ctx, alias, line)
            names.append(name)
            aliases.append(alias)
        self.imports.append(ImportRef(line, module, level, names, aliases, n.end_point[0] + 1))

    def module_variables(self) -> None:
        """One ``variable`` node per name assigned at module level that no def/class/import also binds."""
        top = self.scopes[0].bindings
        for name in sorted(self.module_assigns):
            if any(b[0] in ("def", "import") for b in top.get(name, [])):
                continue
            stmts = self.module_assigns[name]
            first = stmts[0]
            rng = self.cols.range(first)
            sig = _text_no_comments(first)
            if len(sig) > 200:
                sig = sig[:199] + "…"
            meta = {"assignments": len(stmts), "constant_style": name.isupper()}
            nid = make_id(LANG, self.rel, name)
            self.nodes.append(Node(nid, "variable", LANG, name, self.rel, rng, sig, False, meta))
            self.edges.append(Edge(self.file_id, nid, "contains", "static", Site(self.rel, rng.start.line)))
            # What the defining statement (the node's own range) reads: resolved into reads edges
            # variable -> import / other module variable, like a function's.
            self._collect_definition_loads(first, nid)

    def _collect_definition_loads(self, stmt: TSNode, owner: str) -> None:
        """Module-scope names loaded by ``stmt``, skipping names bound inside it by a lambda or a comprehension."""
        stack: list[tuple[TSNode, frozenset[str]]] = [(stmt, frozenset())]
        while stack:
            x, local = stack.pop()
            if x.type == "identifier":
                name = _text(x)
                if name not in local and is_load(x):
                    self.names.append(NameRef(0, owner, name, x.start_point[0] + 1))
                continue
            if x.type == "lambda":
                local = local | frozenset(_param_names(x.child_by_field_name("parameters")))
            elif x.type in _COMPREHENSIONS:
                bound = [n for c in x.named_children if c.type == "for_in_clause"
                         for n in _target_names(c.child_by_field_name("left"))]
                local = local | frozenset(bound)
            stack.extend((c, local) for c in x.children)


def extract(file: SourceFile) -> ParsedFile:
    rel = file.rel_path
    file_id = make_id(LANG, rel)
    name = rel.rsplit("/", 1)[-1]
    try:
        src = file.read_bytes()
    except OSError as exc:
        empty = Range(Position(1, 0), Position(1, 0))
        node = Node(file_id, "file", LANG, name, rel, empty, None, False, {"module": module_name(rel), "read_error": True})
        return ParsedFile(file, [node], [], None, error=f"cannot read: {exc}")

    tree = _parser().parse(src)
    ex = _Extractor(file, src)
    ex.run(tree.root_node)
    ex.module_variables()
    if tree.root_node.has_error:
        ex.file_meta["parse_error"] = True
    file_node = Node(
        file_id, "file", LANG, name, rel,
        Range(Position(1, 0), ex.cols.pos(tree.root_node.end_point)),
        None, False, ex.file_meta,
    )
    refs = FileRefs(rel, ex.scopes, ex.calls, ex.imports, ex.classes, ex.names, ex.import_binds)
    error = "syntax errors (partial extraction)" if tree.root_node.has_error else None
    return ParsedFile(file, [file_node, *ex.nodes], ex.edges, refs, error)
