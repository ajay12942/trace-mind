"""Step 2: build a static call graph of a Python repo with tree-sitter + networkx.

We keep the resolution deliberately dumb for Context 0: a call is linked to a
definition purely by matching the bare function name. That is good enough for a
tiny, predictable sample repo and avoids drowning in scope-resolution logic.
"""

from __future__ import annotations

from pathlib import Path

import networkx as nx
from tree_sitter import Parser
from tree_sitter_language_pack import get_language

_PARSER = Parser(get_language("python"))


def _callee_name(func_node, source: bytes) -> str | None:
    """Return the bare name being called, or None if we can't tell."""
    if func_node is None:
        return None
    if func_node.type == "identifier":
        return source[func_node.start_byte : func_node.end_byte].decode()
    if func_node.type == "attribute":
        attr = func_node.child_by_field_name("attribute")
        if attr is not None:
            return source[attr.start_byte : attr.end_byte].decode()
    return None


def _walk(node, source: bytes, current_func: str | None, filename: str,
          graph: nx.DiGraph, defs: dict[str, str], calls: list[tuple]):
    if node.type == "function_definition":
        name_node = node.child_by_field_name("name")
        fname = source[name_node.start_byte : name_node.end_byte].decode()
        node_id = f"{filename}:{fname}"
        line = node.start_point[0] + 1
        end_line = node.end_point[0] + 1
        code = source[node.start_byte : node.end_byte].decode()
        graph.add_node(node_id, file=filename, func=fname, line=line,
                       end_line=end_line, code=code)
        defs[fname] = node_id
        for child in node.children:
            _walk(child, source, node_id, filename, graph, defs, calls)
        return

    if node.type == "call":
        callee = _callee_name(node.child_by_field_name("function"), source)
        if callee and current_func:
            calls.append((current_func, callee, node.start_point[0] + 1))

    for child in node.children:
        _walk(child, source, current_func, filename, graph, defs, calls)


def build_graph(repo_path: str | Path) -> nx.DiGraph:
    """Scan every .py file under repo_path and return a call graph.

    Nodes are ``"file.py:func"``; edges are ``caller -> callee``.
    """
    repo = Path(repo_path)
    graph = nx.DiGraph()
    defs: dict[str, str] = {}
    calls: list[tuple] = []

    for py_file in sorted(repo.rglob("*.py")):
        source = py_file.read_bytes()
        tree = _PARSER.parse(source)
        _walk(tree.root_node, source, None, py_file.name, graph, defs, calls)

    # Resolve each recorded call to a known definition and add the edge.
    for caller_id, callee_name, line in calls:
        callee_id = defs.get(callee_name)
        if callee_id is not None:
            graph.add_edge(caller_id, callee_id, line=line)

    return graph


def print_graph(graph: nx.DiGraph) -> None:
    """Dump nodes and edges to the terminal (the Step 2 'done' check)."""
    print(f"Nodes ({graph.number_of_nodes()}):")
    for node_id, data in sorted(graph.nodes(data=True)):
        print(f"  {node_id}  (line {data.get('line', '?')})")

    print(f"\nEdges ({graph.number_of_edges()}):")
    for src, dst, data in sorted(graph.edges(data=True)):
        print(f"  {src} -> {dst}  (call at line {data.get('line', '?')})")
