"""Error-to-function mapping: certainty levels, unmatched frames, path resolution, call path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codemind.adapters.python import PythonAdapter
from codemind.core.context import GraphIndex, MappingError, map_error
from codemind.core.context.mapping import resolve_file
from codemind.core.graph.builder import build_graph
from codemind.tests.conftest import EXAMPLE, write_tree

FIXTURES = Path(__file__).parent / "fixtures" / "traces"
FOSSOLOGY = Path(__file__).resolve().parents[2] / "fossology_mcp"


def index_for(root: Path) -> GraphIndex:
    graph, _ = build_graph(root, [PythonAdapter()])
    return GraphIndex(graph.to_json(), [PythonAdapter()])


@pytest.fixture(scope="module")
def example() -> GraphIndex:
    return index_for(EXAMPLE)


@pytest.fixture
def make(tmp_path):
    def mk(files: dict[str, str]) -> GraphIndex:
        return index_for(write_tree(tmp_path, files))
    return mk


def graph_edge_keys(ix: GraphIndex) -> set[str]:
    return {json.dumps(e, sort_keys=True) for e in ix.doc["edges"]}


def trace(*frames: tuple[str, int, str], exc: str = "RuntimeError: boom") -> str:
    lines = ["Traceback (most recent call last):"]
    for f, line, fn in frames:
        lines.append(f'  File "{f}", line {line}, in {fn}')
    return "\n".join(lines + [exc, ""])


# --------------------------------------------------------------------------- direct


def test_traceback_maps_each_project_frame_to_innermost_function_direct(example):
    r = map_error(example, (FIXTURES / "sample_app_direct.txt").read_text())
    assert r["input"] == {"mode": "traceback", "language": "python"}
    assert [(f["status"], f["certainty"]) for f in r["frames"]] == \
        [("external", None)] * 2 + [("mapped", "direct")] * 6
    assert [f["matches"] for f in r["frames"][2:]] == [
        ["python:app/main.py"], ["python:app/main.py::main"], ["python:app/main.py::build_report"],
        ["python:app/models.py::Circle.describe"], ["python:app/models.py::Circle.area"],
        ["python:app/models.py::Circle.square"]]
    assert all(m["certainty"] == "direct" for m in r["matches"])
    assert r["matches"][1]["evidence"] == [{"type": "frame", "frame": 3, "file": "app/main.py", "line": 30}]
    assert r["matches"][1]["ref"] == {"file": "app/main.py", "start": 27, "end": 31}
    assert r["unmatched"] == []
    assert r["exception"] == {"type": "TypeError", "message": "can't multiply sequence by non-int of type 'str'",
                              "chained": []}


def test_innermost_function_wins_for_nested_defs(make):
    ix = make({"a.py": "def outer():\n    def inner():\n        raise ValueError()\n    inner()\n"})
    r = map_error(ix, trace(("a.py", 3, "inner"), ("a.py", 4, "outer")))
    assert [f["matches"] for f in r["frames"]] == [["python:a.py::outer.<locals>.inner"], ["python:a.py::outer"]]


def test_lambda_frame_maps_to_enclosing_function(make):
    ix = make({"a.py": "def f(xs):\n    return sorted(xs, key=lambda x: 1 / x)\n"})
    r = map_error(ix, trace(("a.py", 2, "<lambda>")))
    assert r["frames"][0]["matches"] == ["python:a.py::f"] and r["frames"][0]["certainty"] == "direct"


def test_external_frames_are_never_mapped_and_non_project_files_are_unmatched(example):
    r = map_error(example, (FIXTURES / "sample_app_external.txt").read_text())
    st = [(f["status"], f["external_reason"]) for f in r["frames"]]
    assert st == [("mapped", None), ("external", "stdlib"), ("external", "site-packages"), ("unmatched", None)]
    assert [m["node"] for m in r["matches"]] == ["python:app/main.py::main"]
    assert r["unmatched"] == [{"frame": 3, "reason": "file_not_in_project", "file": "/home/dev/scratch/helpers.py",
                               "line": 4, "function": "_encode"}]


# --------------------------------------------------------------------------- lines outside functions / mismatches


def test_line_outside_any_function_is_not_direct(example):
    # main.py line 20 is the module-level ACTIONS assignment.
    r = map_error(example, trace((str(EXAMPLE / "app" / "main.py"), 20, "dispatch")))
    f = r["frames"][0]
    assert f["certainty"] == "symbol" and "line_outside_function" in f["warnings"]
    assert r["matches"][0]["node"] == "python:app/main.py::dispatch"
    assert r["matches"][0]["certainty"] == "symbol"


def test_line_outside_any_function_with_unknown_name_is_unmatched(example):
    r = map_error(example, trace(("app/main.py", 20, "nowhere")))
    assert r["frames"][0]["status"] == "unmatched" and r["matches"] == []
    assert r["unmatched"][0]["reason"] == "line_outside_function"


def test_module_frame_maps_to_file_node(example):
    r = map_error(example, trace(("app/main.py", 35, "<module>")))
    assert r["matches"][0]["node"] == "python:app/main.py"
    assert r["matches"][0]["evidence"][0]["scope"] == "module"


def test_name_line_mismatch_is_downgraded(example):
    # Line 12 is inside build_report, but the frame claims slugify (stale trace or edited file).
    r = map_error(example, trace(("app/main.py", 12, "slugify")))
    assert r["frames"][0]["status"] == "unmatched"
    assert r["unmatched"][0]["reason"] == "name_line_mismatch"
    r = map_error(example, trace(("app/main.py", 12, "main")))
    assert r["frames"][0]["certainty"] == "symbol" and "name_line_mismatch" in r["frames"][0]["warnings"]


# --------------------------------------------------------------------------- symbol


def test_name_only_with_one_match(example):
    r = map_error(example, "slugify")
    assert r["input"]["mode"] == "symbol"
    assert [(m["node"], m["certainty"]) for m in r["matches"]] == [("python:app/utils.py::slugify", "symbol")]
    assert r["matches"][0]["warnings"] == []


def test_name_only_qualified(example):
    r = map_error(example, "Circle.area")
    assert [m["node"] for m in r["matches"]] == ["python:app/models.py::Circle.area"]
    r = map_error(example, "app.utils.normalize")
    assert [m["node"] for m in r["matches"]] == ["python:app/utils.py::normalize"]


def test_name_only_with_several_matches_returns_all(make):
    ix = make({"a.py": "def run():\n    pass\n", "b.py": "class K:\n    def run(self):\n        pass\n"})
    r = map_error(ix, "run")
    assert [m["node"] for m in r["matches"]] == ["python:a.py::run", "python:b.py::K.run"]
    assert all(m["certainty"] == "symbol" and m["warnings"] == ["ambiguous_name"] for m in r["matches"])
    assert all(m["evidence"][0]["alternatives"] == 2 for m in r["matches"])


def test_unknown_name_is_unmatched(example):
    r = map_error(example, "does_not_exist")
    assert r["matches"] == [] and r["unmatched"] == [{"query": "does_not_exist", "reason": "no_function_named"}]


def test_frame_with_unresolvable_file_falls_back_to_symbol(example):
    r = map_error(example, trace(("/elsewhere/zzz.py", 3, "normalize")))
    f = r["frames"][0]
    assert f["certainty"] == "symbol" and "file_not_in_project" in f["warnings"]
    assert r["matches"][0]["node"] == "python:app/utils.py::normalize"


# --------------------------------------------------------------------------- candidate


def test_plain_message_gives_candidates_never_direct(example):
    r = map_error(example, "could not convert radius for the circle area")
    assert r["input"]["mode"] == "message"
    assert r["matches"] and all(m["certainty"] == "candidate" for m in r["matches"])
    assert all(0 < m["score"] <= 1 for m in r["matches"])
    scores = [(-m["score"], m["node"]) for m in r["matches"]]
    assert scores == sorted(scores)
    assert r["matches"][0]["node"] == "python:app/models.py::Circle.area"  # name equals a term


def test_lone_exception_line_is_message_mode_with_exception(example):
    r = map_error(example, "TypeError: slugify got bad text")
    assert r["input"]["mode"] == "message" and r["exception"]["type"] == "TypeError"
    assert r["matches"][0]["node"] == "python:app/utils.py::slugify"
    assert "typeerror" not in r["matches"][0]["evidence"][0]["terms"]


def test_string_literal_match_ranks_first(make):
    ix = make({"v.py": (
        "def check_id(folder_id):\n"
        "    if folder_id < 1:\n"
        "        raise ValueError(f\"'folder_id' must be a positive integer, got {folder_id}.\")\n"
        "def check_upload(upload_id):\n"
        "    if upload_id < 1:\n"
        "        raise ValueError(f\"'upload_id' must be a positive integer, got {upload_id}.\")\n")})
    r = map_error(ix, "'folder_id' must be a positive integer, got -1.")
    top, second = r["matches"][:2]
    assert top["node"] == "python:v.py::check_id"
    assert top["evidence"][0]["hits"][0] == {"kind": "string_literal", "line": 3,
                                             "text": "'folder_id' must be a positive integer, got {…}."}
    assert second["node"] == "python:v.py::check_upload"
    assert second["evidence"][0]["hits"][0]["kind"] == "string_literal_words"
    assert top["score"] > second["score"]


def test_message_with_no_hits_is_reported(example):
    r = map_error(example, "zzzz qqqq wwww")
    assert r["matches"] == [] and r["unmatched"][0]["reason"] == "no_candidates"


# --------------------------------------------------------------------------- path resolution


def test_path_suffix_resolution(make, tmp_path):
    ix = make({"pkg/a/util.py": "def f():\n    pass\n", "pkg/b/util.py": "def g():\n    pass\n",
               "pkg/solo.py": "def h():\n    pass\n"})
    assert resolve_file(ix, "/deploy/pkg/a/util.py") == ("pkg/a/util.py", "suffix", [])
    assert resolve_file(ix, r"D:\x\pkg\b\util.py") == ("pkg/b/util.py", "suffix", [])
    assert resolve_file(ix, "/other/solo.py") == ("pkg/solo.py", "suffix_basename", [])
    assert resolve_file(ix, "/other/util.py") == (None, "ambiguous_path", ["pkg/a/util.py", "pkg/b/util.py"])
    assert resolve_file(ix, "pkg/a/util.py") == ("pkg/a/util.py", "relative", [])
    assert resolve_file(ix, "./pkg/a/util.py") == ("pkg/a/util.py", "relative", [])
    assert resolve_file(ix, str(tmp_path / "pkg" / "a" / "util.py")) == ("pkg/a/util.py", "absolute", [])
    assert resolve_file(ix, str(tmp_path / "missing.py")) == (None, "file_not_in_project", [])
    assert resolve_file(ix, "/nowhere/else.py") == (None, "file_not_in_project", [])


def test_ambiguous_path_frame_lists_candidates(make):
    ix = make({"a/util.py": "x = 1\n", "b/util.py": "y = 2\n"})
    r = map_error(ix, trace(("/srv/util.py", 1, "<module>")))
    assert r["unmatched"] == [{"frame": 0, "reason": "ambiguous_path", "file": "/srv/util.py", "line": 1,
                               "function": "<module>", "candidates": ["a/util.py", "b/util.py"]}]


# --------------------------------------------------------------------------- call path


def test_call_path_uses_only_existing_edges_with_provenance(example):
    r = map_error(example, (FIXTURES / "sample_app_direct.txt").read_text())
    steps = r["call_path"]["steps"]
    assert [(s["from"], s["to"], s["edge"]["provenance"]) for s in steps] == [
        ("python:app/main.py", "python:app/main.py::main", "static"),
        ("python:app/main.py::main", "python:app/main.py::build_report", "static"),
        ("python:app/main.py::build_report", "python:app/models.py::Circle.describe", "inferred"),
        ("python:app/models.py::Circle.describe", "python:app/models.py::Circle.area", "static"),
        ("python:app/models.py::Circle.area", "python:app/models.py::Circle.square", "static"),
    ]
    assert steps[1]["edge"]["site"] == {"file": "app/main.py", "line": 30}
    keys = graph_edge_keys(example)
    assert all(json.dumps(s["edge"], sort_keys=True) in keys for s in steps)
    assert r["call_path"]["gaps"] == []


def test_call_path_reports_gaps_instead_of_inventing_edges(make):
    ix = make({"a.py": "def f():\n    g = globals()['h']\n    g()\ndef h():\n    raise ValueError()\n"})
    r = map_error(ix, trace(("a.py", 3, "f"), ("a.py", 5, "h")))
    assert r["call_path"]["steps"] == []
    assert r["call_path"]["gaps"] == [{"from": "python:a.py::f", "to": "python:a.py::h", "frames": [0, 1],
                                       "reason": "no_edge_in_graph"}]


def test_external_frame_between_project_frames_is_a_gap(example):
    r = map_error(example, trace(("app/main.py", 30, "main"), ("/usr/lib/python3.12/json/__init__.py", 231, "dumps"),
                                 ("app/main.py", 12, "build_report")))
    assert r["call_path"]["gaps"][0]["reason"] == "external_between"


# --------------------------------------------------------------------------- node input, determinism, errors


def test_selected_node(example):
    r = map_error(example, node="python:app/utils.py::slugify")
    assert r["input"]["mode"] == "node"
    assert r["matches"][0]["certainty"] == "selected"
    with pytest.raises(MappingError):
        map_error(example, node="python:nope.py::x")
    with pytest.raises(MappingError):
        map_error(example, node="python:<external>::json.dumps")
    with pytest.raises(MappingError):
        map_error(example, text="   ")
    with pytest.raises(MappingError):
        map_error(example)


def test_mapping_is_deterministic(example):
    text = (FIXTURES / "sample_app_direct.txt").read_text()
    a = json.dumps(map_error(example, text), sort_keys=True)
    b = json.dumps(map_error(index_for(EXAMPLE), text), sort_keys=True)
    assert a == b


# --------------------------------------------------------------------------- FOSSology MCP (constructed traceback)


@pytest.mark.skipif(not FOSSOLOGY.is_dir(), reason="FOSSology MCP repository not present")
def test_fossology_create_folder_constructed_traceback():
    ix = index_for(FOSSOLOGY)
    r = map_error(ix, (FIXTURES / "fossology_create_folder.txt").read_text())
    assert [f["status"] for f in r["frames"]] == ["external", "external", "mapped", "mapped", "mapped"]
    assert [m["node"] for m in r["matches"]] == [
        "python:server.py::create_folder", "python:validators.py::validate_create_folder",
        "python:validators.py::_validate_folder_id"]
    assert all(m["certainty"] == "direct" for m in r["matches"])
    assert [(s["from"], s["to"]) for s in r["call_path"]["steps"]] == [
        ("python:server.py::create_folder", "python:validators.py::validate_create_folder"),
        ("python:validators.py::validate_create_folder", "python:validators.py::_validate_folder_id")]
    assert r["call_path"]["gaps"] == []


@pytest.mark.skipif(not FOSSOLOGY.is_dir(), reason="FOSSology MCP repository not present")
def test_fossology_message_candidates():
    ix = index_for(FOSSOLOGY)
    r = map_error(ix, (FIXTURES / "fossology_message.txt").read_text())
    assert r["matches"][0]["node"] == "python:validators.py::_validate_folder_id"
    assert all(m["certainty"] == "candidate" for m in r["matches"])
