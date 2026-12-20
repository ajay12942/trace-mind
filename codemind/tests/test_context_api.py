"""Phase 3 API, black-box through the Rust server and its Python context-engine worker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codemind.cli.start import launch_server
from codemind.core.graph.builder import build_graph
from codemind.adapters.python import PythonAdapter
from codemind.tests.conftest import EXAMPLE
from codemind.tests.server_utils import Client, ensure_server_binary, q, serve

FIXTURES = Path(__file__).parent / "fixtures" / "traces"
DIRECT = (FIXTURES / "sample_app_direct.txt").read_text()
DISPATCH = "python:app/main.py::dispatch"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with serve(EXAMPLE, tmp_path_factory.mktemp("ctx")) as c:
        yield c


def graph_edges(client) -> set[str]:
    return {json.dumps({k: e[k] for k in e}, sort_keys=True) for e in client.get("/api/graph")[1]["edges"]}


def test_health_reports_engine(client):
    assert client.get("/api/health")[1]["context_engine"] is True


def test_post_error_traceback(client):
    status, r = client.post("/api/error", {"text": DIRECT})
    assert status == 200
    assert [m["certainty"] for m in r["matches"]] == ["direct"] * 6
    assert [f["status"] for f in r["frames"][:2]] == ["external", "external"]
    edges = graph_edges(client)
    assert all(json.dumps(s["edge"], sort_keys=True) in edges for s in r["call_path"]["steps"])


def test_post_error_name_message_and_node(client):
    assert client.post("/api/error", {"text": "slugify"})[1]["matches"][0]["certainty"] == "symbol"
    r = client.post("/api/error", {"text": "the circle area went wrong"})[1]
    assert r["matches"] and {m["certainty"] for m in r["matches"]} == {"candidate"}
    r = client.post("/api/error", {"node": DISPATCH})[1]
    assert r["matches"][0]["certainty"] == "selected"
    status, r = client.post("/api/error", {"node": "python:nope.py::x"})
    assert status == 400 and r["error"]["code"] == "bad_request"


def test_post_slice_matches_engine_and_is_deterministic(client):
    a = client.post("/api/slice", {"text": DIRECT, "max_functions": 4})
    b = client.post("/api/slice", {"text": DIRECT, "max_functions": 4})
    assert a == b and a[0] == 200
    s = a[1]
    assert s["totals"]["functions"] <= 4 and s["cut"]
    edges = graph_edges(client)
    for it in s["items"]:
        assert it["reason"] and it["ref"]
        assert it["via"] is None or json.dumps(it["via"], sort_keys=True) in edges
    # a mapping from /api/error can be passed back; it is re-checked against the graph
    m = client.post("/api/error", {"text": DIRECT})[1]
    assert client.post("/api/slice", {"mapping": m, "max_functions": 4})[1] == s
    m["matches"][0]["node"] = "python:app/main.py::invented"
    assert client.post("/api/slice", {"mapping": m})[0] == 400


def test_retrieval_routes(client):
    status, f = client.get(f"/api/function/{q(DISPATCH)}")
    assert status == 200 and f["source"].startswith("def dispatch(")
    assert [c["node"] for c in f["constants"]] == ["python:app/main.py::ACTIONS"]
    callers = client.get(f"/api/callers/{q('python:app/utils.py::slugify')}")[1]["callers"]
    assert [c["node"] for c in callers] == ["python:app/main.py::build_report", "python:tests/test_utils.py::test_slugify"]
    callees = client.get(f"/api/callees/{q(DISPATCH)}")[1]["callees"]
    assert callees[0]["edges"][0]["provenance"] == "inferred"
    related = client.get(f"/api/related/{q('python:app/utils.py::slugify')}")[1]
    assert [t["node"] for t in related["tests"]] == ["python:tests/test_utils.py::test_slugify"]
    assert client.get(f"/api/function/{q('python:app/main.py::ACTIONS')}")[0] == 400
    assert client.get(f"/api/function/{q('python:x.py::y')}")[0] == 404


def test_readiness_flow_over_http(client):
    body = {"node": DISPATCH, "session": "http-1"}
    r = client.post("/api/readiness", body)[1]
    assert r["ready"] is False
    assert [m["what"] for m in r["missing"]] == ["function", "constant"]
    client.get("/api/source?path=app/main.py&start=23&end=24&session=http-1")  # the function, via get_file
    r = client.post("/api/readiness", body)[1]
    assert [m["what"] for m in r["missing"]] == ["constant"]
    client.get("/api/source?path=app/main.py&start=20&end=20&session=http-1")
    assert client.post("/api/readiness", body)[1]["ready"] is True
    log = client.get("/api/session/http-1")[1]["entries"]
    assert [e["op"] for e in log] == ["file", "file"]
    assert client.get("/api/session/never")[0] == 404


def test_source_with_session_keeps_root_rules(client):
    assert client.get("/api/source?path=../x&session=s")[0] == 403
    status, body = client.get("/api/source?path=app/utils.py&start=4&end=5&session=s")
    assert status == 200 and body["language"] == "python" and body["start"] == 4 and len(body["sha256"]) == 64


def test_post_rules(client):
    assert client.post("/api/error", None, raw=b'{"text": "x"}', headers={"Content-Type": "text/plain"})[0] == 415
    assert client.post("/api/error", {"text": "x"}, headers={"Origin": "http://evil.example"})[0] == 403
    assert client.post("/api/error", {"text": "x"}, headers={"Origin": f"http://127.0.0.1:{client.port}"})[0] == 200
    assert client.post("/api/error", None, raw=b"not json")[0] == 400
    assert client.post("/api/error", None, raw=b"[1]")[0] == 400
    assert client.post("/api/error", {"text": "x" * 300_000})[0] == 413
    assert client.post("/api/graph", {})[0] == 405  # every other route stays read-only
    assert client.post("/api/source", {})[0] == 405


def test_engine_unavailable_answers_503_and_phase2_still_works(tmp_path):
    ensure_server_binary()
    graph, _ = build_graph(EXAMPLE, [PythonAdapter()])
    gp = tmp_path / "graph.json"
    gp.write_bytes(graph.dumps().encode("utf-8"))
    server = launch_server(EXAMPLE, gp, 0, static_dir=None, engine=False)
    try:
        c = Client(server.port)
        assert c.get("/api/health")[1]["context_engine"] is False
        status, body = c.post("/api/error", {"text": "slugify"})
        assert status == 503 and body["error"]["code"] == "engine_unavailable"
        assert c.get("/api/graph")[0] == 200
        assert c.get("/api/source?path=app/utils.py")[0] == 200
    finally:
        server.stop()


def test_no_relationship_absent_from_graph(client):
    """Acceptance 7: every edge in every context output exists in the Phase 1 graph."""
    edges = graph_edges(client)
    outputs = [
        client.post("/api/error", {"text": DIRECT})[1]["call_path"]["steps"],
        client.post("/api/slice", {"text": DIRECT})[1],
        client.get(f"/api/callers/{q('python:app/utils.py::slugify')}")[1],
        client.get(f"/api/callees/{q(DISPATCH)}")[1],
    ]

    def walk(x):
        if isinstance(x, dict):
            if {"from", "to", "kind", "provenance"} <= x.keys():
                yield x
            for v in x.values():
                yield from walk(v)
        elif isinstance(x, list):
            for v in x:
                yield from walk(v)

    found = [e for o in outputs for e in walk(o)]
    assert found
    for e in found:
        edge = {k: e[k] for k in ("from", "to", "kind", "provenance", "site", "metadata") if k in e}
        assert json.dumps(edge, sort_keys=True) in edges, edge
