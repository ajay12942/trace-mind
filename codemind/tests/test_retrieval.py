"""On-demand retrieval, the session log and the edit-readiness check."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from codemind.adapters.python import PythonAdapter
from codemind.core.context.engine import ContextEngine
from codemind.core.context.retrieval import RetrievalError
from codemind.core.graph.builder import build_graph
from codemind.tests.conftest import EXAMPLE, write_tree

PROJECT = {
    "pkg/__init__.py": "",
    "pkg/config.py": "RATE = 0.2\nNAME = 'x'\n",
    "pkg/core.py": (
        "import json\n"                      # 1
        "from pkg.config import (\n"         # 2
        "    RATE,\n"                        # 3
        ")\n"                                # 4
        "LIMIT = 10\n"                       # 5
        "UNUSED = 1\n"                       # 6
        "\n"                                 # 7
        "def helper(x):\n"                   # 8
        "    return x\n"                     # 9
        "\n"                                 # 10
        "def compute(x):\n"                  # 11
        "    if x > LIMIT:\n"                # 12
        "        x = helper(x)\n"            # 13
        "    return json.dumps(x * RATE)\n"  # 14
    ),
    "tests/test_core.py": (
        "from pkg.core import compute\n"
        "def test_compute():\n"
        "    assert compute(1)\n"
        "def test_mentions():\n"
        "    f = compute\n"
        "    assert f\n"
    ),
    "README.md": "# demo\n",
    "docs/CONTRIBUTING.md": "be nice\n",
    ".hidden/AGENTS.md": "hidden\n",
}
COMPUTE = "python:pkg/core.py::compute"


def engine_for(root: Path) -> ContextEngine:
    graph, _ = build_graph(root, [PythonAdapter()])
    return ContextEngine(graph.to_json(), [PythonAdapter()])


@pytest.fixture
def eng(tmp_path) -> ContextEngine:
    return engine_for(write_tree(tmp_path, PROJECT))


# --------------------------------------------------------------------------- get_function


def test_get_function_returns_complete_source_with_imports_and_constants(eng):
    f = eng.function(COMPUTE)
    assert f["ref"] == {"file": "pkg/core.py", "start": 11, "end": 14}
    assert f["source"] == ("def compute(x):\n    if x > LIMIT:\n        x = helper(x)\n"
                           "    return json.dumps(x * RATE)")
    assert [(i["ref"], i["text"]) for i in f["imports"]] == [
        ({"file": "pkg/core.py", "start": 1, "end": 1}, "import json"),
        ({"file": "pkg/core.py", "start": 2, "end": 4}, "from pkg.config import (\n    RATE,\n)"),
    ]
    assert f["imports"][1]["targets"] == ["python:pkg/config.py::RATE"]
    assert [(c["node"], c["ref"], c["text"]) for c in f["constants"]] == [
        ("python:pkg/config.py::RATE", {"file": "pkg/config.py", "start": 1, "end": 1}, "RATE = 0.2"),
        ("python:pkg/core.py::LIMIT", {"file": "pkg/core.py", "start": 5, "end": 5}, "LIMIT = 10"),
    ]
    assert len(f["sha256"]) == 64


def test_get_function_on_example_matches_file_text():
    eng = engine_for(EXAMPLE)
    f = eng.function("python:app/models.py::Circle.area")
    lines = (EXAMPLE / "app" / "models.py").read_text().split("\n")
    assert f["source"] == "\n".join(lines[13:15])
    assert [i["text"] for i in f["imports"]] == ["import math"]


def test_get_function_errors(eng):
    with pytest.raises(RetrievalError) as e:
        eng.function("python:pkg/core.py::nope")
    assert e.value.code == "not_found"
    with pytest.raises(RetrievalError) as e:
        eng.function("python:pkg/core.py::LIMIT")
    assert e.value.code == "bad_request"


# --------------------------------------------------------------------------- callers / callees / related


def test_callers_and_callees_with_provenance(eng):
    callees = eng.callees(COMPUTE)["callees"]
    assert [c["node"] for c in callees] == ["python:<external>::json.dumps", "python:pkg/core.py::helper"]
    assert callees[0]["ref"] is None  # external: no source in the project
    assert callees[1]["edges"] == [{"from": COMPUTE, "to": "python:pkg/core.py::helper", "kind": "calls",
                                    "provenance": "static", "site": {"file": "pkg/core.py", "line": 13}}]
    callers = eng.callers("python:pkg/core.py::helper")["callers"]
    assert [c["node"] for c in callers] == [COMPUTE]
    assert callers[0]["signature"] == "def compute(x)"


def test_related_tests_and_instruction_files(eng):
    r = eng.related(COMPUTE)
    assert [(t["node"], t["evidence"]) for t in r["tests"]] == [
        ("python:tests/test_core.py::test_compute", "calls_edge"),
        ("python:tests/test_core.py::test_mentions", "name_reference"),
    ]
    assert r["tests"][1]["lines"] == [5]
    assert [i["path"] for i in r["instructions"]] == ["README.md", "docs/CONTRIBUTING.md"]  # hidden dirs excluded


# --------------------------------------------------------------------------- get_file and path restriction


def test_get_file_ranges(eng):
    f = eng.file("pkg/core.py", 2, 4)
    assert (f["path"], f["start"], f["end"], f["total_lines"]) == ("pkg/core.py", 2, 4, 14)
    assert f["text"] == "from pkg.config import (\n    RATE,\n)"
    whole = eng.file("pkg\\config.py")  # no range: the file verbatim, as /api/source serves it
    assert whole["text"] == (eng.index.root / "pkg" / "config.py").read_bytes().decode()
    assert whole["total_lines"] == 2


@pytest.mark.parametrize("path, code", [
    ("../outside.txt", "forbidden"),
    ("/etc/passwd", "forbidden"),
    ("C:/Windows/win.ini", "forbidden"),
    (".hidden/AGENTS.md", "forbidden"),
    ("pkg/../../x", "forbidden"),
    ("nope.py", "not_found"),
    ("", "bad_request"),
    ("pkg", "bad_request"),
])
def test_get_file_path_restriction(eng, path, code):
    with pytest.raises(RetrievalError) as e:
        eng.file(path)
    assert e.value.code == code


def test_get_file_refuses_symlink_out_of_root(tmp_path):
    root = write_tree(tmp_path / "proj", {"a.py": "x = 1\n"})
    (tmp_path / "secret.txt").write_text("s\n")
    try:
        os.symlink(tmp_path / "secret.txt", root / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    with pytest.raises(RetrievalError) as e:
        engine_for(root).file("link.txt")
    assert e.value.code == "forbidden"


def test_handle_maps_errors_to_status(eng):
    assert eng.handle("file", {"path": "../x"})[0] == 403
    assert eng.handle("function", {"node": "python:x.py::y"})[0] == 404
    assert eng.handle("function", {})[0] == 400
    assert eng.handle("slice", {"node": COMPUTE, "depth": 99})[0] == 400
    assert eng.handle("readiness", {"node": COMPUTE, "session": "bad id!"})[0] == 400
    assert eng.handle("nope", {})[0] == 404
    status, body = eng.handle("error", {"text": "compute"})
    assert status == 200 and body["matches"][0]["node"] == COMPUTE


# --------------------------------------------------------------------------- readiness


def missing(r):
    return [(m["what"], m["ref"]["file"], m["ref"]["start"], m["ref"]["end"]) for m in r["missing"]]


def test_not_ready_before_retrieval_and_missing_list_is_exact(eng):
    r = eng.readiness("s1", COMPUTE)
    assert r["ready"] is False
    assert missing(r) == [
        ("function", "pkg/core.py", 11, 14),
        ("import", "pkg/core.py", 1, 1),
        ("import", "pkg/core.py", 2, 4),
        ("constant", "pkg/config.py", 1, 1),
        ("constant", "pkg/core.py", 5, 5),
    ]
    assert r["required"] == r["missing"] and r["stale"] == []


def test_ready_after_function_imports_and_constants_retrieved_piecewise(eng):
    eng.file("pkg/core.py", 11, 14, session="s1")  # the function only
    assert missing(eng.readiness("s1", COMPUTE)) == [
        ("import", "pkg/core.py", 1, 1), ("import", "pkg/core.py", 2, 4),
        ("constant", "pkg/config.py", 1, 1), ("constant", "pkg/core.py", 5, 5)]
    eng.file("pkg/core.py", 1, 3, session="s1")  # first import and part of the second
    assert missing(eng.readiness("s1", COMPUTE)) == [
        ("import", "pkg/core.py", 2, 4), ("constant", "pkg/config.py", 1, 1), ("constant", "pkg/core.py", 5, 5)]
    eng.file("pkg/core.py", 4, 5, session="s1")  # rest of the import and LIMIT
    assert missing(eng.readiness("s1", COMPUTE)) == [("constant", "pkg/config.py", 1, 1)]
    eng.file("pkg/config.py", session="s1")
    r = eng.readiness("s1", COMPUTE)
    assert r["ready"] is True and r["missing"] == []


def test_get_function_alone_makes_it_ready_but_only_in_that_session(eng):
    eng.function(COMPUTE, session="a")
    assert eng.readiness("a", COMPUTE)["ready"] is True
    assert eng.readiness("b", COMPUTE)["ready"] is False


def test_slice_signatures_do_not_count_as_retrieval(eng):
    eng.slice(session="s", node=COMPUTE)
    r = eng.readiness("s", COMPUTE)
    assert r["ready"] is False
    assert ("function", "pkg/core.py", 11, 14) in missing(r)
    # but the constant and import statements the slice handed out in full are covered
    assert ("constant", "pkg/core.py", 5, 5) not in missing(r)
    log = eng.session_log("s")["entries"]
    assert any(e["op"] == "slice" and e["node"] == COMPUTE and e["covers_text"] is False for e in log)


def test_changed_file_makes_coverage_stale(eng, tmp_path):
    eng.function(COMPUTE, session="s")
    assert eng.readiness("s", COMPUTE)["ready"] is True
    p = tmp_path / "pkg" / "config.py"
    p.write_text("RATE = 0.3\nNAME = 'x'\n", encoding="utf-8")
    r = eng.readiness("s", COMPUTE)
    assert r["ready"] is False and r["missing"] == []
    assert [(s["what"], s["ref"]["file"]) for s in r["stale"]] == [("constant", "pkg/config.py")]


def test_session_log_records_everything_in_order(eng):
    eng.slice(session="s", node=COMPUTE)
    eng.callers(COMPUTE, session="s")
    eng.function(COMPUTE, session="s")
    eng.file("README.md", session="s")
    ops = [e["op"] for e in eng.session_log("s")["entries"]]
    assert ops[0] == "slice" and "callers" in ops
    assert ops[-6:] == ["function", "function.import", "function.import", "function.constant",
                        "function.constant", "file"]
    assert [e["seq"] for e in eng.session_log("s")["entries"]] == list(range(1, len(ops) + 1))
    with pytest.raises(RetrievalError):
        eng.session_log("never-used")


def test_sessions_are_bounded(eng):
    for i in range(40):
        eng.function(COMPUTE, session=f"s{i}")
    assert eng.readiness("s39", COMPUTE)["ready"] is True
    assert eng.readiness("s0", COMPUTE)["ready"] is False  # evicted (least recently used)


# --------------------------------------------------------------------------- what a constant's definition needs

# Constructed project with the FOSSology server.py shape: run() uses ``client``, a module variable defined
# in another file as ``client = Client(TIMEOUT)``; TIMEOUT is ``BASE * 10``. The Client import (settings.py:2)
# and BASE are needed to understand run(), though run() never names them.
CHAIN = {
    "pkg/__init__.py": "",
    "pkg/lib.py": "class Client:\n    def __init__(self, t):\n        self.t = t\n",
    "pkg/settings.py": (
        "import logging\n"                      # 1
        "from pkg.lib import Client\n"          # 2
        "BASE = 2\n"                            # 3
        "TIMEOUT = BASE * 10\n"                 # 4
        "client = Client(TIMEOUT)\n"            # 5
        "log = logging.getLogger('x')\n"        # 6: not used by run()
    ),
    "pkg/app.py": (
        "from pkg.settings import client\n"     # 1
        "import os\n"                           # 2
        "def run():\n"                          # 3
        "    return client.get(os.sep)\n"       # 4
    ),
}
RUN = "python:pkg/app.py::run"
S = "python:pkg/settings.py::"


@pytest.fixture
def chain(tmp_path) -> ContextEngine:
    return engine_for(write_tree(tmp_path, CHAIN))


def test_get_function_includes_what_its_constants_definitions_use(chain):
    f = chain.function(RUN)
    assert [(i["ref"]["file"], i["ref"]["start"], i["text"], i["used_by"]) for i in f["imports"]] == [
        ("pkg/app.py", 1, "from pkg.settings import client", [RUN]),
        ("pkg/app.py", 2, "import os", [RUN]),
        ("pkg/settings.py", 2, "from pkg.lib import Client", [S + "client"]),  # only through the constant
    ]
    assert [(c["name"], c["ref"]["start"], c["used_by"]) for c in f["constants"]] == [
        ("BASE", 3, [S + "TIMEOUT"]),
        ("TIMEOUT", 4, [S + "client"]),
        ("client", 5, [RUN]),
    ]  # log (line 6) and the logging import are not needed


def test_readiness_requires_imports_and_constants_reached_through_constants(chain):
    assert missing(chain.readiness("s", RUN)) == [
        ("function", "pkg/app.py", 3, 4),
        ("import", "pkg/app.py", 1, 1), ("import", "pkg/app.py", 2, 2), ("import", "pkg/settings.py", 2, 2),
        ("constant", "pkg/settings.py", 3, 3), ("constant", "pkg/settings.py", 4, 4),
        ("constant", "pkg/settings.py", 5, 5),
    ]
    chain.file("pkg/app.py", session="s")
    chain.file("pkg/settings.py", 4, 5, session="s")  # the constants it names, not their own dependencies
    r = chain.readiness("s", RUN)
    assert missing(r) == [("import", "pkg/settings.py", 2, 2), ("constant", "pkg/settings.py", 3, 3)]
    assert [m["used_by"] for m in r["missing"]] == [[S + "client"], [S + "TIMEOUT"]]
    chain.function(RUN, session="t")
    assert chain.readiness("t", RUN)["ready"] is True


def test_slice_includes_constant_dependencies_with_the_edge_that_brought_them(chain):
    s = chain.slice(node=RUN)
    got = {i["key"]: i for i in s["items"] if i["kind"] in ("constant", "import")}
    imp = got["import:pkg/settings.py:2"]
    assert (imp["via"]["from"], imp["via"]["kind"], imp["via"]["provenance"], imp["depth"]) == \
        (S + "client", "reads", "static", 2)
    base = got["node:" + S + "BASE"]
    assert (base["via"]["from"], base["depth"]) == (S + "TIMEOUT", 3)
    assert "node:" + S + "log" not in got and "import:pkg/settings.py:1" not in got
    edges = {(e["from"], e["to"], e["kind"]) for e in chain.index.doc["edges"]}
    assert all((i["via"]["from"], i["via"]["to"], i["via"]["kind"]) in edges for i in got.values())
