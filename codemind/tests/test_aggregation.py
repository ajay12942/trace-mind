"""File-level aggregation: derived only from graph edges, counts conserved."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pytest

from codemind.tests.conftest import EXAMPLE, write_tree
from codemind.tests.server_utils import edge_id, serve

REPO = Path(__file__).resolve().parents[2]
FOSSOLOGY = REPO / "fossology_mcp"

FILES = {
    "b.py": "class Worker:\n    def run(self):\n        pass\n\ndef helper():\n    pass\n\ndef other():\n    pass\n",
    "a.py": (
        "import b\n"
        "from b import helper\n"
        "\n"
        "def one():\n"
        "    helper()\n"
        "    helper()\n"
        "    b.other()\n"
        "\n"
        "def two(w):\n"
        "    w.run()\n"
        "    print('x')\n"
        "\n"
        "def three():\n"
        "    one()\n"
    ),
}


@pytest.fixture(scope="module")
def crafted(tmp_path_factory):
    root = write_tree(tmp_path_factory.mktemp("agg"), FILES)
    with serve(root, tmp_path_factory.mktemp("g")) as client:
        _, fe = client.get("/api/file-edges")
        _, doc = client.get("/api/graph")
        yield fe, doc


def by_kind(fe, frm, to):
    return {e["kind"]: e for e in fe["edges"] if e["from"] == frm and e["to"] == to}


def test_many_calls_collapse_into_one_edge(crafted):
    fe, doc = crafted
    calls = by_kind(fe, "python:a.py", "python:b.py")["calls"]
    assert calls["count"] == 4  # helper() x2, b.other(), w.run()
    expected = {
        edge_id(e) for e in doc["edges"]
        if e["kind"] == "calls" and e["from"].startswith("python:a.py::") and e["to"].startswith("python:b.py::")
    }
    assert {u["edge_id"] for u in calls["underlying"]} == expected
    assert sorted(u["site"]["line"] for u in calls["underlying"]) == [5, 6, 7, 10]


def test_import_gives_file_level_import_edge(crafted):
    fe, _ = crafted
    imports = by_kind(fe, "python:a.py", "python:b.py")["imports"]
    assert imports["count"] == 2 and imports["style"] == "static"
    assert sorted(u["site"]["line"] for u in imports["underlying"]) == [1, 2]


def test_mixed_provenance_breakdown(crafted):
    fe, _ = crafted
    calls = by_kind(fe, "python:a.py", "python:b.py")["calls"]
    assert calls["style"] == "mixed"
    assert calls["provenance"] == {"static": 3, "inferred": 1, "observed": 0}
    inferred = [u for u in calls["underlying"] if u["provenance"] == "inferred"]
    assert inferred[0]["to"] == "python:b.py::Worker.run" and inferred[0]["reason"] == "name_match"


def test_external_and_same_file_edges_are_not_file_level(crafted):
    fe, _ = crafted
    pairs = {(e["from"], e["to"]) for e in fe["edges"]}
    assert pairs == {("python:a.py", "python:b.py")}
    assert fe["totals"]["dropped"]["external_target"] >= 1  # print()
    assert fe["totals"]["dropped"]["same_file"] >= 1  # three() -> one()


def expected_projection(doc):
    """Independent Python projection of the graph onto file nodes."""
    nodes = {n["id"]: n for n in doc["nodes"]}
    groups = defaultdict(set)
    for e in doc["edges"]:
        if e["kind"] in ("contains", "reads"):  # reads: context overlay only, never on the map
            continue
        a, b = nodes[e["from"]], nodes[e["to"]]
        if a["kind"] == "external" or b["kind"] == "external" or a["file"] == b["file"]:
            continue
        key = (f"{a['language']}:{a['file']}", f"{b['language']}:{b['file']}", e["kind"])
        groups[key].add(edge_id(e))
    return groups


def check_conservation(fe, doc):
    groups = expected_projection(doc)
    got = {(e["from"], e["to"], e["kind"]): {u["edge_id"] for u in e["underlying"]} for e in fe["edges"]}
    assert got == groups  # same aggregated edges, same underlying edge ids
    for e in fe["edges"]:
        assert e["count"] == len(e["underlying"]) >= 1
        assert sum(e["provenance"].values()) == e["count"]
        all_static = e["provenance"]["static"] == e["count"]
        assert (e["style"] == "static") == all_static
    non_contains = sum(1 for e in doc["edges"] if e["kind"] not in ("contains", "reads"))
    d = fe["totals"]["dropped"]
    assert fe["totals"]["underlying_edges"] + d["external_target"] + d["same_file"] + d["outside_any_file"] == non_contains
    assert fe["totals"]["underlying_edges"] == sum(e["count"] for e in fe["edges"])


def test_conservation_crafted(crafted):
    check_conservation(*crafted)


def test_conservation_example(tmp_path):
    with serve(EXAMPLE, tmp_path) as client:
        check_conservation(client.get("/api/file-edges")[1], client.get("/api/graph")[1])


@pytest.mark.skipif(not FOSSOLOGY.is_dir(), reason="FOSSology MCP repository not in workspace")
def test_conservation_fossology(tmp_path):
    with serve(FOSSOLOGY, tmp_path) as client:
        fe, doc = client.get("/api/file-edges")[1], client.get("/api/graph")[1]
        check_conservation(fe, doc)
        assert fe["edges"], "expected cross-file edges in FOSSology MCP"
