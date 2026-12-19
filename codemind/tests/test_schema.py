import copy

import pytest
from jsonschema import Draft202012Validator

from codemind.core.ir.model import Edge, Graph, Node, Position, Range, Site, external_id, make_id
from codemind.core.ir.validate import GraphValidationError, collect_errors, load_schema, validate_graph


def minimal_graph() -> dict:
    g = Graph(root="/proj", languages={"python"})
    fid, fn = make_id("python", "a.py"), make_id("python", "a.py", "main")
    ext = external_id("python", "os.getcwd")
    g.add_node(Node(fid, "file", "python", "a.py", "a.py", Range(Position(1, 0), Position(3, 0))))
    g.add_node(Node(fn, "function", "python", "main", "a.py", Range(Position(1, 0), Position(2, 15)), "def main()", True))
    g.add_node(Node(ext, "external", "python", "os.getcwd", None, None))
    g.add_edge(Edge(fid, fn, "contains", "static", Site("a.py", 1)))
    g.add_edge(Edge(fn, ext, "calls", "static", Site("a.py", 2)))
    return g.to_json()


def test_schema_is_valid_draft_2020_12():
    Draft202012Validator.check_schema(load_schema())


def test_minimal_graph_is_valid():
    validate_graph(minimal_graph())


def test_example_graph_is_valid(example_doc):
    validate_graph(example_doc)


def mutate(fn):
    doc = copy.deepcopy(minimal_graph())
    fn(doc)
    return collect_errors(doc)


def file_node(doc):
    return next(n for n in doc["nodes"] if n["kind"] == "file")


@pytest.mark.parametrize(
    "change, expected",
    [
        (lambda d: d.update(schema_version="0.2"), "schema_version"),
        (lambda d: d.pop("edges"), "edges"),
        (lambda d: d.update(extra=1), "Additional properties"),
        (lambda d: file_node(d).update(kind="widget"), "kind"),
        (lambda d: file_node(d).update(range=None), "range"),
        (lambda d: file_node(d).update(range={"start": [0, 0], "end": [1, 0]}), "start"),
        (lambda d: file_node(d).pop("signature"), "signature"),
        (lambda d: d["edges"][0].update(provenance="guessed"), "provenance"),
        (lambda d: d["edges"][0].update(kind="likes"), "kind"),
        (lambda d: d["nodes"][0].update(entry_point=True), "entry_point"),  # external entry point
        (lambda d: d["edges"].append(dict(d["edges"][0], to="python:b.py::nope", site=None)), "is not a node"),
        (lambda d: d["nodes"].append(dict(d["nodes"][1])), "duplicate node ids"),
        (lambda d: d["nodes"].reverse(), "not sorted"),
        (lambda d: d["edges"].reverse(), "canonical order"),
    ],
)
def test_invalid_graphs_are_rejected(change, expected):
    errors = mutate(change)
    assert errors, "mutation should make the graph invalid"
    assert any(expected in e for e in errors), errors


def test_validate_graph_raises():
    doc = minimal_graph()
    doc["schema_version"] = "9"
    with pytest.raises(GraphValidationError):
        validate_graph(doc)


def test_observed_is_allowed_by_schema_but_not_emitted(example_doc):
    assert "observed" in load_schema()["$defs"]["edge"]["properties"]["provenance"]["enum"]
    assert all(e["provenance"] != "observed" for e in example_doc["edges"])


def test_identical_edges_are_deduplicated():
    g = Graph(root="/p", languages={"python"})
    fid = make_id("python", "a.py")
    g.add_node(Node(fid, "file", "python", "a.py", "a.py", Range(Position(1, 0), Position(1, 0))))
    g.add_edge(Edge(fid, fid, "imports", "static", Site("a.py", 1)))
    g.add_edge(Edge(fid, fid, "imports", "static", Site("a.py", 1)))
    assert len(g.to_json()["edges"]) == 1
