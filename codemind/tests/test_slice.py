"""Initial slice: contents, reasons, references, provenance, determinism and budget."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codemind.adapters.python import PythonAdapter
from codemind.core.context import GraphIndex, map_error
from codemind.core.context.index import edge_view
from codemind.core.context.slice import SliceError, build_slice, slice_for
from codemind.core.graph.builder import build_graph
from codemind.tests.conftest import EXAMPLE

FIXTURES = Path(__file__).parent / "fixtures" / "traces"
FOSSOLOGY = Path(__file__).resolve().parents[2] / "fossology_mcp"
DIRECT = (FIXTURES / "sample_app_direct.txt").read_text()


def index_for(root: Path) -> GraphIndex:
    graph, _ = build_graph(root, [PythonAdapter()])
    return GraphIndex(graph.to_json(), [PythonAdapter()])


@pytest.fixture(scope="module")
def ix() -> GraphIndex:
    return index_for(EXAMPLE)


def by_key(s: dict) -> dict[str, dict]:
    return {i["key"]: i for i in s["items"]}


def graph_edges(ix: GraphIndex) -> set[str]:
    return {json.dumps(edge_view(e), sort_keys=True) for e in ix.doc["edges"]}


def test_slice_contents_and_reasons(ix):
    s = slice_for(ix, text=DIRECT)
    items = by_key(s)
    # innermost error location first, with surrounding lines and the frame line highlighted
    first = s["items"][0]
    assert first["kind"] == "error_location" and first["node"] == "python:app/models.py::Circle.square"
    assert first["ref"] == {"file": "app/models.py", "start": 9, "end": 15} and first["highlight_line"] == 12
    assert "return x * x" in first["text"]
    # functions on the call path carry every reason they qualify for
    area = items["node:python:app/models.py::Circle.area"]
    assert area["reason"] == ["call_path", "focus", "caller", "callee"]
    assert area["signature"] == "def area(self) -> float"
    assert area["certainty"] == "direct"
    # the constant used by dispatch is not in the path; ACTIONS is not in the slice
    assert "node:python:app/main.py::ACTIONS" not in items
    # imports used by the path functions
    imports = [i for i in s["items"] if i["kind"] == "import"]
    assert [(i["ref"]["file"], i["ref"]["start"], i["text"]) for i in imports] == [
        ("app/main.py", 3, "import json"),
        ("app/main.py", 4, "import sys"),
        ("app/main.py", 6, "from app.models import Circle"),
        ("app/main.py", 7, "from app.utils import slugify"),
        ("app/models.py", 3, "import math"),
    ]
    assert all(i["via"]["kind"] == "reads" and i["via"]["metadata"]["via"] == "import" for i in imports)
    assert "python:<external>::math.sqrt" in s["external_dependencies"]


def test_every_item_has_reason_ref_and_provenance_from_the_graph(ix):
    s = slice_for(ix, text=DIRECT)
    edges = graph_edges(ix)
    assert s["items"]
    for it in s["items"]:
        assert it["reason"], it
        r = it["ref"]
        assert r["file"] and 1 <= r["start"] <= r["end"], it
        if it["node"] is not None:
            assert it["node"] in ix.nodes
        if it["via"] is None:
            assert it["certainty"] in ("direct", "symbol", "selected", "candidate"), it  # brought in by the mapping
        else:
            assert json.dumps(it["via"], sort_keys=True) in edges  # brought in by an existing edge
            assert it["via"]["provenance"] in ("static", "inferred")
    for e in s["relationships"]:
        assert json.dumps(e, sort_keys=True) in edges


def test_slice_is_deterministic(ix):
    a = json.dumps(slice_for(ix, text=DIRECT), sort_keys=True)
    b = json.dumps(slice_for(index_for(EXAMPLE), text=DIRECT), sort_keys=True)
    assert a == b


def test_budget_cut_off_is_reported(ix):
    full = slice_for(ix, text=DIRECT)
    s = slice_for(ix, text=DIRECT, max_functions=2, max_lines=20)
    assert s["totals"]["functions"] <= 2 and s["totals"]["lines"] <= 20
    assert s["cut"] and s["totals"]["cut"] == len(s["cut"])
    kept, cut = {i["key"] for i in s["items"]}, {c["key"] for c in s["cut"]}
    assert kept | cut == {i["key"] for i in full["items"]}  # nothing silently dropped
    assert not kept & cut
    assert {c["limit"] for c in s["cut"]} <= {"max_functions", "max_lines"}
    # the innermost function survives a tight function budget
    assert "node:python:app/models.py::Circle.square" in kept


def test_depth_controls_callers(ix):
    s0 = slice_for(ix, node="python:app/utils.py::normalize", depth=0)
    s1 = slice_for(ix, node="python:app/utils.py::normalize", depth=1)
    s2 = slice_for(ix, node="python:app/utils.py::normalize", depth=2)
    callers = lambda s: sorted(i["node"] for i in s["items"] if "caller" in i["reason"])
    assert callers(s0) == []
    assert callers(s1) == ["python:app/utils.py::slugify"]
    assert callers(s2) == ["python:app/main.py::build_report", "python:app/utils.py::slugify",
                           "python:tests/test_utils.py::test_slugify"]
    depth2 = by_key(s2)["node:python:app/main.py::build_report"]
    assert depth2["depth"] == 2 and depth2["via"]["to"] == "python:app/utils.py::slugify"


def test_selected_node_slice_includes_constant(ix):
    s = slice_for(ix, node="python:app/main.py::dispatch")
    const = by_key(s)["node:python:app/main.py::ACTIONS"]
    assert const["kind"] == "constant" and const["text"] == 'ACTIONS = {"report": build_report}'
    assert const["via"] == {"from": "python:app/main.py::dispatch", "to": "python:app/main.py::ACTIONS",
                            "kind": "reads", "provenance": "static", "site": {"file": "app/main.py", "line": 24},
                            "metadata": {"via": "module_variable"}}
    callee = by_key(s)["node:python:app/main.py::build_report"]
    assert callee["via"]["provenance"] == "inferred" and callee["via"]["metadata"]["reason"] == "dispatch_table"


def test_candidates_focus_only_top_three(ix):
    m = map_error(ix, "circle radius area square describe")
    assert len(m["matches"]) > 3
    s = build_slice(ix, m)
    assert s["focus"] == [x["node"] for x in m["matches"][:3]]
    assert all(by_key(s)[f"node:{n}"]["certainty"] == "candidate" for n in s["focus"])


def test_forged_mapping_is_rejected(ix):
    m = map_error(ix, DIRECT)
    bad = json.loads(json.dumps(m))
    bad["matches"][0]["node"] = "python:app/main.py::invented"
    with pytest.raises(SliceError):
        build_slice(ix, bad)
    bad = json.loads(json.dumps(m))
    bad["call_path"]["steps"][0]["edge"]["provenance"] = "observed"
    with pytest.raises(SliceError):
        build_slice(ix, bad)
    with pytest.raises(SliceError):
        build_slice(ix, m, depth=9)
    with pytest.raises(SliceError):
        slice_for(ix)


@pytest.mark.skipif(not FOSSOLOGY.is_dir(), reason="FOSSology MCP repository not present")
def test_fossology_slice_small_and_focused():
    fix = index_for(FOSSOLOGY)
    s = slice_for(fix, text=(FIXTURES / "fossology_create_folder.txt").read_text())
    items = by_key(s)
    assert s["items"][0]["node"] == "python:validators.py::_validate_folder_id"
    assert s["items"][0]["highlight_line"] == 88
    assert "node:python:validators.py::_MAX_NAME_LEN" in items
    imp = items["import:server.py:24"]
    assert imp["ref"]["end"] > imp["ref"]["start"]  # the multi-line "from validators import (...)" in full
    assert s["totals"]["functions"] <= 12 and s["totals"]["lines"] <= 300
