"""Identifiers and string literals of a Python file, for candidate search.

Parsed with tree-sitter; the file is never imported or run. F-string
placeholders become ``PLACEHOLDER``; implicitly concatenated literals
(``"a" "b"``) are joined into one token, as Python joins them.
"""

from __future__ import annotations

from tree_sitter import Node as TSNode

from codemind.adapters.base import PLACEHOLDER, SourceFile, Token
from codemind.adapters.python.extract import _parser


def _string_value(node: TSNode) -> str:
    if node.type == "concatenated_string":
        return "".join(_string_value(c) for c in node.named_children if c.type == "string")
    out: list[str] = []
    for c in node.children:
        if c.type in ("string_start", "string_end"):
            continue
        if c.type == "interpolation":
            out.append(PLACEHOLDER)
        else:
            out.append((c.text or b"").decode("utf-8", errors="replace"))
    return "".join(out)


def tokens(file: SourceFile) -> list[Token]:
    try:
        src = file.read_bytes()
    except OSError:
        return []
    tree = _parser().parse(src)
    out: list[Token] = []
    stack = [tree.root_node]
    while stack:
        n = stack.pop()
        if n.type in ("string", "concatenated_string"):
            out.append(Token("string", _string_value(n), n.start_point[0] + 1))
            # identifiers inside f-string placeholders still count as identifiers
            parts = [n] if n.type == "string" else [s for s in n.named_children if s.type == "string"]
            for s in parts:
                stack.extend(c for c in s.children if c.type == "interpolation")
            continue
        if n.type == "identifier":
            out.append(Token("identifier", (n.text or b"").decode("utf-8", errors="replace"), n.start_point[0] + 1))
            continue
        stack.extend(n.children)
    out.sort(key=lambda t: (t.line, t.kind, t.text))
    return out
