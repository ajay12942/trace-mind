"""Phase 4: get_context_bundle — budgets, determinism, locations, nothing invented, wrapping."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from codemind.core.agent import wire
from codemind.core.agent.tools import BY_NAME
from codemind.tests.support.agent_utils import Agent

HERE = Path(__file__).resolve()
DEMO = HERE.parents[1] / "examples" / "agent_demo"
FOSS = HERE.parents[2] / "fossology_mcp"
TRACE = (DEMO / "traces" / "reserve_all.txt").read_text("utf-8")


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEMIND_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture
def demo(tmp_path):
    return Agent(DEMO, tmp_path / "g")


def _walk(obj, path=()):
    if isinstance(obj, dict):
        yield path, obj
        for k, v in obj.items():
            yield from _walk(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, path + (i,))


def test_error_bundle_finds_the_bug(demo):
    b = demo.ok("get_context_bundle", {"kind": "error", "error_text": TRACE})
    jsonschema.validate(b, BY_NAME["get_context_bundle"]["outputSchema"])
    prim = {p["id"]: p for p in b["primary"]}
    assert "python:inventory/stock.py::reserve" in prim
    assert prim["python:inventory/stock.py::reserve"]["certainty"] == "direct"
    callers = {c["id"] for c in b["callers"]}
    assert "python:inventory/orders.py::place_order" in callers or "python:inventory/orders.py::place_order" in prim


def test_deterministic(demo, tmp_path):
    args = {"kind": "error", "error_text": TRACE}
    a1, a2 = demo.call("get_context_bundle", args), demo.call("get_context_bundle", args)
    other = Agent(DEMO, tmp_path / "g2")
    a3 = other.call("get_context_bundle", args)
    assert a1["text"] == a2["text"] == a3["text"]


def test_locations_match_graph_and_disk(demo):
    b = demo.ok("get_context_bundle", {"kind": "error", "error_text": TRACE})
    nodes = demo.engine.index.nodes
    checked = 0
    for p in b["primary"] + b["callers"] + b["callees"]:
        n = nodes[p["id"]]  # nothing invented: every id is a graph node
        assert (p["file"], p["start"]) == (n["file"], n["range"]["start"][0])
        if isinstance(p.get("source"), dict):
            lines = (DEMO / p["file"]).read_text("utf-8").splitlines()
            assert p["source"]["text"].rstrip("\n") == "\n".join(lines[p["start"] - 1:p["end"]])
            checked += 1
    assert checked >= 1


def test_every_node_reference_exists(demo):
    b = demo.ok("get_context_bundle", {"kind": "understand_feature", "task": "reserve stock for an order"})
    nodes = demo.engine.index.nodes
    for path, d in _walk(b):
        for key in ("id", "node", "from", "to"):
            v = d.get(key)
            if isinstance(v, str) and v.startswith("python:"):
                assert v in nodes, (path, key, v)


def test_repository_text_is_wrapped(demo):
    b = demo.ok("get_context_bundle", {"kind": "error", "error_text": TRACE})
    wrapped = [d for _, d in _walk(b) if wire.is_wrapped(d)]
    assert wrapped, "no wrapped repository text"
    for d in wrapped:
        assert d["untrusted"] is True and d["origin"] == "repository"
    # raw source lines never appear unwrapped
    raw = json.dumps({k: v for k, v in b.items() if k not in ("primary", "callers", "callees", "constants", "imports",
                                                              "tests", "notice", "mapping")})
    assert "raise OutOfStock" not in raw


def test_budgets_on_fossology(tmp_path):
    a = Agent(FOSS, tmp_path / "g")
    for max_tokens in (2000, 3000, 6000, 20000):
        out = a.call("get_context_bundle", {"kind": "understand_feature", "task": "folders uploads jobs reports",
                                            "budget": {"max_tokens": max_tokens}})
        b = out["structured"]
        est = wire.est_tokens(len(out["text"]))
        assert b["stats"]["est_tokens"] == est
        assert est <= max_tokens or b["stats"]["budget"]["over_budget"] is True
        assert len(b["primary"]) >= 1
    small = a.ok("get_context_bundle", {"kind": "understand_feature", "task": "folders uploads jobs reports",
                                        "budget": {"max_functions": 2, "max_source_lines": 20}})
    assert small["stats"]["budget"]["used_functions"] <= 2
    assert small["stats"]["budget"]["used_source_lines"] <= 20


def test_bad_budget_is_an_error_with_next_step(demo):
    out = demo.call("get_context_bundle", {"kind": "error", "error_text": "x", "budget": {"max_tokens": 10}})
    assert out["is_error"]
    err = json.loads(out["text"])["error"]
    assert err["code"] == "bad_request" and err["next_step"]


def test_candidates_never_presented_as_confirmed(tmp_path):
    a = Agent(FOSS, tmp_path / "g")
    b = a.ok("get_context_bundle", {"kind": "locate_implementation", "task": "where are upload ids validated"})
    for p in b["primary"]:
        assert p["certainty"] == "candidate" and p["candidate"] is True
    codes = {n["code"] for n in b["coverage"]["notes"]}
    assert "candidates_not_confirmed" in codes and "not_exhaustive" in codes


def test_no_message_discourages_native_tools(demo):
    texts = [demo.call(t, a)["text"] for t, a in [
        ("get_context_bundle", {"kind": "error", "error_text": TRACE}), ("get_map", {}),
        ("get_function", {"node": "nope"}), ("get_file", {"path": "../outside.txt"})]]
    texts += [t["description"] for t in BY_NAME.values()]
    for t in texts:
        low = t.lower()
        for bad in ("do not use your own", "don't use your", "instead of your own tools", "avoid using grep",
                    "avoid your", "do not read files", "only use codemind"):
            assert bad not in low, (bad, t[:200])
