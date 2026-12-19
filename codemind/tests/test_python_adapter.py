"""Python adapter: ids, ranges, signatures, provenance, entry points, detection."""

from pathlib import Path

from codemind.adapters.python import PythonAdapter
from codemind.tests.conftest import EXAMPLE, edges, node

M = "python:app/main.py"
MODELS = "python:app/models.py"
UTILS = "python:app/utils.py"
EXT = "python:<external>::"


def call(doc, frm, to):
    found = edges(doc, "calls", frm, to)
    assert found, f"no call edge {frm} -> {to}"
    return found[0]


# --------------------------------------------------------------- example project


def test_ids_and_kinds(example_doc):
    ids = {n["id"]: n["kind"] for n in example_doc["nodes"]}
    assert ids[M] == "file"
    assert ids[f"{M}::build_report"] == "function"
    assert ids[f"{MODELS}::Circle"] == "class"
    assert ids[f"{MODELS}::Circle.area"] == "function"
    assert ids[f"{EXT}math.sqrt"] == "external"


def test_ranges_are_exact(example_doc):
    fn = node(example_doc, f"{UTILS}::normalize")
    assert fn["range"] == {"start": [4, 0], "end": [5, 31]}
    method = node(example_doc, f"{MODELS}::Circle.area")
    assert method["range"] == {"start": [14, 4], "end": [15, 49]}
    # decorated definitions include their decorators
    assert node(example_doc, f"{MODELS}::Circle.square")["range"]["start"] == [10, 4]
    assert node(example_doc, UTILS)["range"] == {"start": [1, 0], "end": [10, 0]}


def test_signatures(example_doc):
    assert node(example_doc, f"{UTILS}::slugify")["signature"] == 'def slugify(text: str, sep: str = "-") -> str'
    assert node(example_doc, f"{MODELS}::Circle")["signature"] == "class Circle"
    assert node(example_doc, f"{MODELS}::Circle.square")["metadata"]["decorators"] == ["staticmethod"]


def test_contains_hierarchy(example_doc):
    assert edges(example_doc, "contains", MODELS, f"{MODELS}::Circle")
    assert edges(example_doc, "contains", f"{MODELS}::Circle", f"{MODELS}::Circle.describe")


def test_same_file_call_is_static(example_doc):
    assert call(example_doc, f"{UTILS}::slugify", f"{UTILS}::normalize")["provenance"] == "static"


def test_cross_file_import_and_call_are_static(example_doc):
    assert call(example_doc, f"{M}::build_report", f"{UTILS}::slugify")["provenance"] == "static"
    assert call(example_doc, f"{M}::build_report", f"{MODELS}::Circle")["provenance"] == "static"
    assert edges(example_doc, "imports", M, MODELS)[0]["provenance"] == "static"
    assert edges(example_doc, "imports", M, UTILS)[0]["site"] == {"file": "app/main.py", "line": 7}


def test_methods_via_self_are_static(example_doc):
    assert call(example_doc, f"{MODELS}::Circle.describe", f"{MODELS}::Circle.area")["provenance"] == "static"
    assert call(example_doc, f"{MODELS}::Circle.area", f"{MODELS}::Circle.square")["provenance"] == "static"


def test_stdlib_and_builtin_calls_go_to_external_nodes(example_doc):
    assert call(example_doc, f"{MODELS}::Circle.describe", f"{EXT}math.sqrt")["provenance"] == "static"
    assert call(example_doc, f"{M}::main", f"{EXT}json.dumps")["provenance"] == "static"
    assert call(example_doc, f"{M}::main", f"{EXT}builtins.print")["provenance"] == "static"
    assert node(example_doc, f"{EXT}math.sqrt")["metadata"]["category"] == "stdlib"
    assert edges(example_doc, "imports", M, f"{EXT}json")


def test_dynamic_calls_are_inferred(example_doc):
    reflect = call(example_doc, f"{M}::run_by_name", f"{EXT}<unresolved>.handler")
    assert reflect["provenance"] == "inferred"
    table = call(example_doc, f"{M}::dispatch", f"{M}::build_report")
    assert table["provenance"] == "inferred" and table["metadata"]["reason"] == "dispatch_table"
    guessed = call(example_doc, f"{M}::build_report", f"{MODELS}::Circle.describe")
    assert guessed["provenance"] == "inferred"


def test_entry_points(example_doc):
    entries = {n["id"]: n["metadata"]["entry_reason"] for n in example_doc["nodes"] if n["entry_point"]}
    assert entries == {M: "main_block", "python:tests/test_utils.py::test_slugify": "test"}


def test_every_static_edge_targets_an_existing_node(example_doc):
    ids = {n["id"] for n in example_doc["nodes"]}
    for e in example_doc["edges"]:
        if e["provenance"] == "static":
            assert e["to"] in ids and e["from"] in ids


# --------------------------------------------------------------- focused cases


def test_unicode_columns_count_code_points(tree):
    doc = tree({"u.py": 'x = "héllo"; y = "日本"\ndef f(): pass\n'})
    assert node(doc, "python:u.py::f")["range"] == {"start": [2, 0], "end": [2, 13]}
    doc = tree({"v.py": 'def g(s="é"): return 1\n'})
    assert node(doc, "python:v.py::g")["range"]["end"] == [1, 22]


def test_nested_functions_use_qualname_and_duplicates_get_ordinals(tree):
    doc = tree({"a.py": (
        "def outer():\n    def inner():\n        pass\n    return inner()\n"
        "class C:\n    @property\n    def x(self): return 1\n    @x.setter\n    def x(self, v): pass\n"
    )})
    assert call(doc, "python:a.py::outer", "python:a.py::outer.<locals>.inner")["provenance"] == "static"
    node(doc, "python:a.py::C.x")
    node(doc, "python:a.py::C.x#2")


def test_shadowed_name_is_not_static(tree):
    doc = tree({"a.py": "def run():\n    pass\n\ndef go(run):\n    run()\n"})
    assert not edges(doc, "calls", "python:a.py::go", "python:a.py::run")
    assert all(e["provenance"] == "inferred" for e in edges(doc, "calls", "python:a.py::go"))


def test_conditional_redefinition_is_inferred(tree):
    doc = tree({"a.py": "import sys\nif sys.platform == 'x':\n    def f(): pass\nelse:\n    def f(): pass\nf()\n"})
    targets = {e["to"]: e["provenance"] for e in edges(doc, "calls", "python:a.py") if "f" in e["to"]}
    assert targets == {"python:a.py::f": "inferred", "python:a.py::f#2": "inferred"}


def test_overridden_self_method_is_inferred(tree):
    doc = tree({"a.py": (
        "class Base:\n    def step(self): pass\n    def run(self):\n        self.step()\n"
        "class Child(Base):\n    def step(self): pass\n"
    )})
    out = {e["to"]: e["provenance"] for e in edges(doc, "calls", "python:a.py::Base.run")}
    assert out == {"python:a.py::Base.step": "inferred", "python:a.py::Child.step": "inferred"}


def test_inherited_method_and_super_resolve(tree):
    doc = tree({"a.py": (
        "class Base:\n    def hello(self): pass\n"
        "class Child(Base):\n    def go(self):\n        self.hello()\n    def hello(self):\n        super().hello()\n"
    )})
    assert call(doc, "python:a.py::Child.hello", "python:a.py::Base.hello")["provenance"] == "static"
    assert call(doc, "python:a.py::Child.go", "python:a.py::Child.hello")["provenance"] == "static"


def test_relative_imports_packages_and_reexports(tree):
    doc = tree({
        "pkg/__init__.py": "from .core import work\n",
        "pkg/core.py": "def work():\n    pass\n",
        "pkg/sub/__init__.py": "",
        "pkg/sub/use.py": "from .. import work\nfrom ..core import work as w2\nimport pkg.core\n\n"
                          "def a():\n    work()\n    w2()\n    pkg.core.work()\n",
    })
    for e in edges(doc, "calls", "python:pkg/sub/use.py::a"):
        assert e["to"] == "python:pkg/core.py::work" and e["provenance"] == "static"
    assert len(edges(doc, "calls", "python:pkg/sub/use.py::a")) == 3
    assert edges(doc, "imports", "python:pkg/sub/use.py", "python:pkg/__init__.py")


def test_third_party_and_unknown_receivers(tree):
    doc = tree({"a.py": "import requests as rq\n\ndef f(x):\n    rq.get('u')\n    x.anything()\n    (lambda: 1)()\n"})
    out = {e["to"]: (e["provenance"], e.get("metadata", {}).get("reason")) for e in edges(doc, "calls", "python:a.py::f")}
    assert out["python:<external>::requests.get"] == ("static", None)
    assert out["python:<external>::<unresolved>.anything"][0] == "inferred"
    assert out["python:<external>::<dynamic>"][0] == "inferred"
    assert node(doc, "python:<external>::requests.get")["metadata"]["category"] == "third_party"


def test_cli_mcp_and_console_script_entry_points(tree):
    doc = tree({
        "pyproject.toml": '[project]\nname="x"\n[project.scripts]\nx = "tool.cli:main"\n',
        "tool/__init__.py": "",
        "tool/cli.py": "import click\n\n@click.command()\ndef hello():\n    pass\n\ndef main():\n    hello()\n",
        "srv.py": "mcp = object()\n\n@mcp.tool()\nasync def lookup(q: str) -> str:\n    return q\n",
        "tests/test_x.py": "class TestX:\n    def test_a(self):\n        pass\n    def helper(self):\n        pass\n",
    })
    reasons = {n["id"]: n["metadata"]["entry_reason"] for n in doc["nodes"] if n["entry_point"]}
    assert reasons == {
        "python:tool/cli.py::hello": "cli_command",
        "python:tool/cli.py::main": "console_script",
        "python:srv.py::lookup": "mcp_handler",
        "python:tests/test_x.py::TestX.test_a": "test",
    }
    assert node(doc, "python:srv.py::lookup")["signature"] == "async def lookup(q: str) -> str"


def test_skips_ignored_directories(tmp_path):
    for rel in ["keep.py", ".git/x.py", "venv/x.py", ".venv/x.py", "__pycache__/x.py", "node_modules/x.py",
                "build/x.py", "dist/x.py", "myenv/lib/x.py"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n")
    (tmp_path / "myenv" / "pyvenv.cfg").write_text("home = /usr\n")
    assert [f.rel_path for f in PythonAdapter().detect(tmp_path)] == ["keep.py"]


def test_does_not_follow_links_out_of_root(tmp_path):
    import os

    root, outside = tmp_path / "proj", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "keep.py").write_text("x = 1\n")
    (outside / "secret.py").write_text("y = 2\n")
    made = False
    try:
        os.symlink(outside, root / "sym", target_is_directory=True)
        made = True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        import _winapi

        try:
            _winapi.CreateJunction(str(outside), str(root / "junction"))
            made = True
        except OSError:
            pass
    if not made:
        import pytest

        pytest.skip("cannot create links on this machine")
    assert [f.rel_path for f in PythonAdapter().detect(root)] == ["keep.py"]


def test_syntax_errors_do_not_crash(tree):
    doc = tree({"bad.py": "def ok():\n    pass\n\ndef broken(:\n    pass\n"})
    assert node(doc, "python:bad.py")["metadata"]["parse_error"] is True
    node(doc, "python:bad.py::ok")


def test_detect_on_example():
    rels = [f.rel_path for f in PythonAdapter().detect(EXAMPLE)]
    assert rels == sorted(rels) and "app/main.py" in rels


def test_analysed_code_is_never_executed(tmp_path):
    marker = tmp_path / "EXECUTED"
    code = f"open({str(marker)!r}, 'w').write('x')\nif __name__ == '__main__':\n    open({str(marker)!r}, 'w')\n"
    (tmp_path / "evil.py").write_text(code)
    (tmp_path / "conftest.py").write_text(code)
    from codemind.tests.conftest import analyze_tree

    analyze_tree(tmp_path)
    assert not marker.exists()
    assert not Path(tmp_path / "__pycache__").exists()
