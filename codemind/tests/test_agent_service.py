"""Phase 4: freshness, refresh_graph, sessions, accounting, usage import, multilingual (in process)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import pytest

from codemind.adapters import default_adapters
from codemind.core.agent import wire
from codemind.core.agent.tools import BY_NAME, TOOL_NAMES
from codemind.core.agent.usage_import import UsageImportError, parse_usage
from codemind.core.graph.builder import build_graph
from codemind.tests.support.agent_utils import Agent
from codemind.tests.support.toy_adapter import ToyAdapter

HERE = Path(__file__).resolve()
DEMO = HERE.parents[1] / "examples" / "agent_demo"
POLY = HERE.parents[1] / "examples" / "polyglot_app"
FOSS = HERE.parents[2] / "fossology_mcp"
TRACE = (DEMO / "traces" / "reserve_all.txt").read_text("utf-8")


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEMIND_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture
def copy(tmp_path):
    dst = tmp_path / "proj"
    shutil.copytree(DEMO, dst, ignore=shutil.ignore_patterns("__pycache__", "TRAP_EXECUTED"))
    return dst


def _err(out: dict) -> dict:
    assert out["is_error"]
    return json.loads(out["text"])["error"]


# ------------------------------------------------------------------ tools


def test_exactly_ten_tools():
    assert list(TOOL_NAMES) == ["get_map", "map_error", "get_slice", "get_function", "get_callers", "get_callees",
                          "get_related", "get_file", "get_context_bundle", "refresh_graph"]
    removed = {"propose_change", "get_proposal_status", "run_tests", "run_repro", "get_evidence", "check_edit_readiness"}
    assert not removed & set(TOOL_NAMES)


def test_every_tool_validates_against_its_output_schema(tmp_path):
    a = Agent(DEMO, tmp_path / "g")
    rid = "python:inventory/stock.py::reserve"
    calls = {"get_map": {}, "map_error": {"text": TRACE}, "get_slice": {"error_text": TRACE},
             "get_function": {"node": rid}, "get_callers": {"node": rid}, "get_callees": {"node": rid},
             "get_related": {"node": rid}, "get_file": {"path": "inventory/stock.py"},
             "get_context_bundle": {"kind": "error", "error_text": TRACE}, "refresh_graph": {}}
    assert set(calls) == set(TOOL_NAMES)
    for tool, args in calls.items():
        jsonschema.validate(a.ok(tool, args), BY_NAME[tool]["outputSchema"])


def test_paths_stay_inside_the_project(tmp_path):
    a = Agent(DEMO, tmp_path / "g")
    for p in ("../README.md", "/etc/passwd", "C:/Windows/win.ini", "inventory/../../x.py"):
        assert _err(a.call("get_file", {"path": p}))["code"] in ("forbidden", "bad_request", "not_found")


# ------------------------------------------------------------------ freshness + refresh


def test_freshness_flags_modified_deleted_added(copy, tmp_path):
    a = Agent(copy, tmp_path / "g")
    assert a.ok("get_function", {"node": "python:inventory/stock.py::reserve"})["freshness"]["stale_files"] == []
    (copy / "inventory/stock.py").write_text((copy / "inventory/stock.py").read_text() + "\n# edit\n")
    (copy / "inventory/errors.py").unlink()
    (copy / "inventory/new_mod.py").write_text("def fresh():\n    return 1\n")
    f = a.ok("get_function", {"node": "python:inventory/stock.py::reserve"})
    assert f["freshness"]["stale_files"] == [{"path": "inventory/stock.py", "reason": "modified"}]
    assert "note" in f["freshness"]
    assert "source" not in json.dumps(f["freshness"])
    st = a.svc.fresh
    assert st.status("inventory/errors.py") == "deleted"
    assert st.status("inventory/new_mod.py") == "added_since_analysis"
    b = a.ok("get_context_bundle", {"kind": "error", "error_text": TRACE})
    reserve = next(p for p in b["primary"] if p["id"].endswith("::reserve"))
    assert reserve["stale"] is True and "source" not in reserve  # stale files carry no source text
    assert "stale_files" in {n["code"] for n in b["coverage"]["notes"]}


def test_refresh_equals_a_fresh_build(copy, tmp_path):
    a = Agent(copy, tmp_path / "g")
    (copy / "inventory/stock.py").write_text((copy / "inventory/stock.py").read_text() + "\n\ndef added():\n    return 2\n")
    r = a.ok("refresh_graph", {})
    assert r["changed"] is True and r["files"]["modified"] == ["inventory/stock.py"]
    assert "python:inventory/stock.py::added" in r["graph_change"]["nodes"]["added"]
    fresh, _ = build_graph(copy, default_adapters())
    assert a.engine.index.doc == fresh.to_json()
    assert a.ok("get_function", {"node": "python:inventory/stock.py::added"})["freshness"]["stale_files"] == []
    again = a.ok("refresh_graph", {})
    assert again["changed"] is False


# ------------------------------------------------------------------ sessions + actors


def test_actor_separation_and_session_lifecycle(tmp_path):
    a = Agent(DEMO, tmp_path / "g")
    svc = a.svc
    assert svc.handle("agent.call", {"_actor": "ui", "token": a.token, "tool": "get_map", "args": {}})[0] == 403
    assert svc.handle("ui.sessions", {"_actor": "agent"})[0] == 403
    assert svc.handle("ui.sessions", {})[0] == 403
    assert svc.handle("refresh", {"_actor": "agent"})[0] == 403
    assert svc.handle("agent.open", {"_actor": "connect"})[0] == 409  # one active session at a time
    assert svc.handle("agent.call", {"_actor": "agent", "token": "forged", "tool": "get_map", "args": {}})[0] in (401, 403)
    a.ok("get_map")
    assert a.ui("ui.end", id=a.session_id)[0] == 200
    assert _err(a.call("get_map"))["code"] == "session_ended"
    st, det = a.ui("ui.session", id=a.session_id)
    assert det["status"] == "ended" and det["history"][-1]["error_code"] == "session_ended"
    assert svc.handle("agent.open", {"_actor": "connect"})[0] == 200


def test_history_log_and_figures(tmp_path):
    a = Agent(DEMO, tmp_path / "g")
    out = a.call("get_context_bundle", {"kind": "error", "error_text": TRACE})
    a.call("get_function", {"node": "nope"})
    st, det = a.ui("ui.session", id=a.session_id)
    h = det["history"]
    assert [c["tool"] for c in h] == ["get_context_bundle", "get_function"]
    assert h[0]["sizes"]["chars"] == len(out["text"])
    assert sum(s["chars"] for s in h[0]["sizes"]["sections"].values()) == h[0]["sizes"]["chars"]
    assert a.ui("ui.result", id=a.session_id, seq=1)[1]["text"] == out["text"]  # exact text the agent received
    f = det["figures"]
    assert set(f) >= {"codemind_retrieval", "whole_file_reference", "agent_reported"}
    assert f["codemind_retrieval"]["chars"] == sum(c["sizes"]["chars"] for c in h)
    assert f["codemind_retrieval"]["est_tokens"] == wire.est_tokens(f["codemind_retrieval"]["chars"])
    assert f["agent_reported"] == {"label": f["agent_reported"]["label"], "available": False, "imports": []}
    wf = f["whole_file_reference"]
    assert wf["chars"] == sum(len((DEMO / p).read_text("utf-8")) for p in wf["paths"])
    blob = json.dumps(f).lower()
    for word in ("saving", "saved", "reduction", "baseline\""):
        assert word not in blob
    log = Path(det["log_path"]).read_text("utf-8").splitlines()
    kinds = [json.loads(x)["type"] for x in log]
    assert kinds == ["session_open", "call", "call"]
    assert json.loads(log[1])["result_text"] == out["text"]
    overlay = {x["node"] for x in det["inspected"]}
    assert "python:inventory/stock.py::reserve" in overlay


# ------------------------------------------------------------------ usage import


CC_RESULT = {"type": "result", "subtype": "success", "usage": {
    "input_tokens": 120, "output_tokens": 45, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 400}}


def test_usage_import_formats(tmp_path):
    u = parse_usage(json.dumps(CC_RESULT), "r.json")
    assert (u["format"], u["input_tokens"], u["output_tokens"], u["cache_read_tokens"], u["cache_write_tokens"]) == \
        ("claude_code_result", 120, 45, 3000, 400)
    stream = "\n".join([json.dumps({"type": "system", "subtype": "init", "model": "m-1", "claude_code_version": "9.9"}),
                        json.dumps(CC_RESULT)])
    u = parse_usage(stream, "s.jsonl")
    assert (u["model"], u["agent_version"]) == ("m-1", "9.9")
    msg = lambda mid, i, o: json.dumps({"type": "assistant", "version": "9.8", "message": {  # noqa: E731
        "id": mid, "model": "m-2", "usage": {"input_tokens": i, "output_tokens": o}}})
    u = parse_usage("\n".join([msg("a", 10, 1), msg("a", 10, 5), msg("b", 7, 2)]), "t.jsonl")
    assert (u["format"], u["input_tokens"], u["output_tokens"], u["messages"]) == ("claude_code_transcript", 17, 7, 2)
    u = parse_usage(json.dumps({"input_tokens": 5, "output_tokens": 6, "agent": "other"}), "g.json")
    assert (u["format"], u["cache_read_tokens"], u["agent"]) == ("generic", None, "other")
    for bad in ("", "not json", json.dumps({"foo": 1}), json.dumps([1, 2])):
        with pytest.raises(UsageImportError):
            parse_usage(bad, "x")


def test_usage_attaches_to_session_and_stays_separate(tmp_path):
    a = Agent(DEMO, tmp_path / "g")
    a.ok("get_map")
    assert a.svc.handle("ui.usage", {"_actor": "agent", "id": a.session_id, "text": "{}"})[0] == 403
    st, r = a.svc.handle("ui.usage", {"_actor": "cli", "id": a.session_id, "text": json.dumps(CC_RESULT), "name": "r.json"})
    assert st == 200 and r["usage"]["input_tokens"] == 120
    f = a.ui("ui.session", id=a.session_id)[1]["figures"]
    assert f["agent_reported"]["available"] is True
    assert f["codemind_retrieval"]["chars"] == a.ui("ui.session", id=a.session_id)[1]["history"][0]["sizes"]["chars"]
    assert a.svc.handle("ui.usage", {"_actor": "ui", "id": a.session_id, "text": "nope"})[0] == 400


# ------------------------------------------------------------------ multilingual


def test_polyglot_python_only(tmp_path):
    a = Agent(POLY, tmp_path / "g")
    b = a.ok("get_context_bundle", {"kind": "understand_feature", "task": "items endpoint and price formatting"})
    assert b["languages_in_graph"] == ["python"]
    assert all(p["language"] == "python" for p in b["primary"])
    cov = b["coverage"]
    assert cov["files_not_analysed"]["by_extension"].get(".ts") == 2
    assert cov["files_not_analysed"]["by_extension"].get(".html") == 1
    assert "cross_language_not_in_graph" in {n["code"] for n in cov["notes"]}
    f = a.ok("get_file", {"path": "frontend/api.ts"})
    assert (f["analysed"], f["language"]) == (False, None)
    assert f["freshness"]["stale_files"] == []  # not analysed is not the same as stale
    py = a.ok("get_file", {"path": "backend/routes.py"})
    assert (py["analysed"], py["language"]) == (True, "python")


def test_bundle_engine_is_language_neutral_with_toy_adapter(tmp_path):
    """TEST-ONLY adapter: proves the engine has no language-specific logic; not TS support."""
    a = Agent(POLY, tmp_path / "g", default_adapters() + [ToyAdapter()])
    b = a.ok("get_context_bundle", {"kind": "locate_implementation", "task": "format price"})
    langs = {p["language"] for p in b["primary"]}
    assert langs == {"python", "toyscript"}
    toy = next(p for p in b["primary"] if p["language"] == "toyscript")
    lines = (POLY / toy["file"]).read_text("utf-8").splitlines()
    assert toy["source"]["untrusted"] is True
    assert toy["source"]["text"].rstrip("\n") == "\n".join(lines[toy["start"] - 1:toy["end"]])
    edges = [e for e in a.engine.index.doc["edges"] if e["kind"] == "calls"]
    assert not any(e["from"].split(":")[0] != e["to"].split(":")[0] for e in edges)  # no cross-language edges
    assert "cross_language_not_in_graph" in {n["code"] for n in b["coverage"]["notes"]}
