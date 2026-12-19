"""Phase 3 graph additions: module-level variable nodes and reads edges (Python adapter)."""

from __future__ import annotations

from codemind.core.ir.validate import validate_graph
from codemind.tests.conftest import edges, node


def reads(doc, frm=None):
    return sorted((e["from"].split(":", 1)[1], e["to"].split(":", 1)[1], e["site"]["line"],
                   e["provenance"], tuple(sorted((e.get("metadata") or {}).items())))
                  for e in edges(doc, "reads", frm=frm))


def test_module_variables_emitted_with_statement_range(tree):
    doc = tree({"m.py": (
        "import os\n"
        "MAX = 3\n"
        "TIMEOUT: float = 2.5\n"
        "logger = os.getenv('X')\n"
        "MAX = 4\n"
        "a, b = 1, 2\n"
        "def f():\n"
        "    inner = 1\n"
        "    return inner\n"
        "COUNT: int\n"
        "f = 5\n"
        "os = None\n"
        "CFG = {\n"
        "    'k': 1,\n"
        "}\n")})
    validate_graph(doc)
    vars_ = {n["name"]: n for n in doc["nodes"] if n["kind"] == "variable"}
    assert sorted(vars_) == ["CFG", "MAX", "TIMEOUT", "logger"]  # no tuple targets, locals, bare annotations, def/import names
    assert vars_["MAX"]["metadata"] == {"assignments": 2, "constant_style": True}
    assert vars_["MAX"]["range"] == {"start": [2, 0], "end": [2, 7]}
    assert vars_["MAX"]["signature"] == "MAX = 3"
    assert vars_["logger"]["metadata"]["constant_style"] is False
    assert vars_["TIMEOUT"]["signature"] == "TIMEOUT: float = 2.5"
    assert vars_["CFG"]["range"]["start"] == [13, 0] and vars_["CFG"]["range"]["end"][0] == 15
    assert edges(doc, "contains", frm="python:m.py", to="python:m.py::MAX")


def test_reads_module_variable_and_import(tree):
    doc = tree({"m.py": (
        "import json\n"
        "from os import path as p\n"
        "LIMIT = 10\n"
        "def f(x):\n"
        "    if x > LIMIT:\n"
        "        return json.dumps(LIMIT)\n"
        "    return p.join('a', 'b')\n")})
    validate_graph(doc)
    assert reads(doc) == [
        ("m.py::f", "<external>::json", 6, "static", (("import_line", 1), ("via", "import"))),
        ("m.py::f", "<external>::os", 7, "static", (("import_line", 2), ("via", "import"))),
        ("m.py::f", "m.py::LIMIT", 5, "static", (("via", "module_variable"),)),  # one edge, first site
    ]


def test_reads_points_where_the_imports_edge_points(tree):
    doc = tree({"a.py": "from b import helper, RATE\ndef f():\n    return helper(RATE)\n",
                "b.py": "RATE = 0.2\ndef helper(x):\n    return x\n"})
    imports_targets = {e["to"] for e in edges(doc, "imports", frm="python:a.py")}
    got = reads(doc, "python:a.py::f")
    assert got == [
        ("a.py::f", "b.py", 3, "static", (("import_line", 1), ("via", "import"))),  # helper: as the imports edge
        ("a.py::f", "b.py::RATE", 3, "static", (("import_line", 1), ("via", "import"))),  # an imported variable
    ]
    assert "python:b.py" in imports_targets


def test_no_reads_for_locals_params_attributes_keywords_or_same_module_defs(tree):
    doc = tree({"m.py": (
        "X = 1\n"
        "Y = 2\n"
        "def g():\n"
        "    pass\n"
        "def f(X, obj):\n"
        "    Y = 3\n"
        "    obj.X = Y\n"
        "    g(X=obj.Y)\n"
        "    return [Y for Y in range(3)]\n")})
    assert reads(doc, "python:m.py::f") == []


def test_reads_from_decorators_annotations_nested_scopes_and_globals(tree):
    doc = tree({"m.py": (
        "from typing import Any\n"
        "import functools\n"
        "N = 1\n"
        "@functools.cache\n"
        "def f(a: Any) -> Any:\n"
        "    g = lambda: N\n"
        "    return g()\n"
        "def h():\n"
        "    global N\n"
        "    N = N + 1\n")})
    got = {(r[0], r[1]) for r in reads(doc)}
    assert ("m.py::f", "<external>::functools") in got  # decorator
    assert ("m.py::f", "<external>::typing") in got  # annotation
    assert ("m.py::f", "m.py::N") in got  # read inside a lambda belongs to the enclosing function
    assert ("m.py::h", "m.py::N") in got


def test_multiline_import_records_end_line(tree):
    doc = tree({"m.py": "from os.path import (\n    join,\n    split,\n)\ndef f():\n    return join(split('a'))\n"})
    imp = edges(doc, "imports", frm="python:m.py")
    assert imp and all(e["metadata"]["end_line"] == 4 for e in imp)
    assert reads(doc) == [("m.py::f", "<external>::os.path", 6, "static", (("import_line", 1), ("via", "import")))]


def test_module_variable_reads_what_its_definition_uses(tree):
    # mcp = FastMCP(...): the variable depends on the import (the FOSSology server.py pattern).
    doc = tree({"m.py": (
        "from mcp_lib import FastMCP\n"          # 1
        "import logging\n"                       # 2
        "mcp = FastMCP('x')\n"                   # 3
        "logger = logging.getLogger(__name__)\n"  # 4
        "BASE = 2\n"                             # 5
        "DOUBLE = BASE * 2\n"                    # 6
        "FNS = [lambda v: v + DOUBLE]\n"         # 7
        "SHADOW = [lambda BASE: BASE]\n"         # 8: lambda parameter, not the module BASE
        "SQ = [BASE for BASE in range(3)]\n"     # 9: comprehension target, not the module BASE
        "COUNT = 0\n"                            # 10
        "COUNT = COUNT + BASE\n"                 # 11: not the node's defining statement
        "def main():\n"                          # 12
        "    mcp.run()\n")})                     # 13
    validate_graph(doc)
    got = [r for r in reads(doc) if r[0] != "m.py::main"]
    assert got == [
        ("m.py::DOUBLE", "m.py::BASE", 6, "static", (("via", "module_variable"),)),
        ("m.py::FNS", "m.py::DOUBLE", 7, "static", (("via", "module_variable"),)),
        ("m.py::logger", "<external>::logging", 4, "static", (("import_line", 2), ("via", "import"))),
        ("m.py::mcp", "<external>::mcp_lib", 3, "static", (("import_line", 1), ("via", "import"))),
    ]
    assert reads(doc, "python:m.py::main") == [("m.py::main", "m.py::mcp", 13, "static", (("via", "module_variable"),))]


def test_module_variable_reads_an_imported_variable(tree):
    doc = tree({"a.py": "from b import RATE\nTAX = RATE * 2\n", "b.py": "RATE = 0.2\n"})
    assert reads(doc, "python:a.py::TAX") == [
        ("a.py::TAX", "b.py::RATE", 2, "static", (("import_line", 1), ("via", "import")))]


def test_example_reads(example_doc):
    validate_graph(example_doc)
    assert node(example_doc, "python:app/main.py::ACTIONS")["kind"] == "variable"
    assert ("app/main.py::dispatch", "app/main.py::ACTIONS", 24, "static", (("via", "module_variable"),)) \
        in reads(example_doc)
    assert len(edges(example_doc, "reads")) == 9
