"""Black-box API tests against the real codemind-server binary."""

from __future__ import annotations

import os
import shutil

import pytest

from codemind.core.ir.validate import validate_graph
from codemind.tests.conftest import EXAMPLE
from codemind.tests.server_utils import edge_id, q, serve

UTILS = "python:app/utils.py"


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """Example project plus hostile files, and a secret just outside the root."""
    base = tmp_path_factory.mktemp("ws")
    root = base / "proj"
    shutil.copytree(EXAMPLE, root)
    (root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    (root / "latin1.txt").write_bytes(b"caf\xe9")
    (root / "big.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    (root / ".env").write_text("SECRET=1")
    outside = base / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("TOKEN = 'leak'\n")
    links = []
    try:
        os.symlink(outside / "secret.py", root / "link.py")
        links.append("link.py")
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        import _winapi

        try:
            _winapi.CreateJunction(str(outside), str(root / "jdir"))
            links.append("jdir/secret.py")
        except OSError:
            pass
    return root, base, links


@pytest.fixture(scope="module")
def api(project, tmp_path_factory):
    root, _, _ = project
    with serve(root, tmp_path_factory.mktemp("graph")) as client:
        yield client


# ------------------------------------------------------------------ health / graph


def test_health(api):
    status, body = api.get("/api/health")
    assert status == 200
    assert body["status"] == "ok" and body["schema_version"] == "0.1"
    assert body["project"]["languages"] == ["python"]
    assert body["counts"]["files"] == 5 and body["counts"]["functions"] == 11
    # Phase 3 added 1 variable (ACTIONS) + its contains edge + 9 reads edges
    assert body["counts"]["edges"] == {"static": 42, "inferred": 7, "observed": 0}


def test_full_graph_is_valid(api):
    status, doc = api.get("/api/graph")
    assert status == 200
    validate_graph(doc)
    assert len(doc["nodes"]) == 32  # 31 + the ACTIONS variable (Phase 3)


def test_file_subset(api):
    status, doc = api.get("/api/graph?file=app/utils.py")
    assert status == 200
    validate_graph(doc)
    ids = {n["id"] for n in doc["nodes"]}
    assert {UTILS, f"{UTILS}::slugify", f"{UTILS}::normalize"} <= ids
    assert "python:app/main.py::build_report" in ids  # a caller from another file
    assert "python:app/models.py::Circle" not in ids


def test_node_subset_depth(api):
    _, d1 = api.get(f"/api/graph?node={q(UTILS + '::normalize')}&depth=1")
    _, d2 = api.get(f"/api/graph?node={q(UTILS + '::normalize')}&depth=2")
    validate_graph(d1)
    validate_graph(d2)
    ids1, ids2 = {n["id"] for n in d1["nodes"]}, {n["id"] for n in d2["nodes"]}
    assert f"{UTILS}::slugify" in ids1 and "python:app/main.py::build_report" not in ids1
    assert "python:app/main.py::build_report" in ids2 and ids1 < ids2


@pytest.mark.parametrize(
    "path, status",
    [
        ("/api/graph?node=nope", 404),
        ("/api/graph?file=nope.py", 404),
        (f"/api/graph?node={q(UTILS)}&depth=6", 400),
        (f"/api/graph?node={q(UTILS)}&depth=-1", 400),
        (f"/api/graph?node={q(UTILS)}&file=app/utils.py", 400),
        ("/api/graph?depth=2", 400),
        ("/api/nope", 404),
    ],
)
def test_graph_errors(api, path, status):
    code, body = api.get(path)
    assert code == status and "message" in body["error"]


# ------------------------------------------------------------------ node details


def test_node_details(api):
    status, body = api.get(f"/api/node/{q(UTILS + '::slugify')}")
    assert status == 200
    assert body["node"]["signature"] == 'def slugify(text: str, sep: str = "-") -> str'
    assert body["parent"] == UTILS
    callers = {c["node"]["id"]: c["provenance"] for c in body["callers"]}
    assert callers == {"python:app/main.py::build_report": "static", "python:tests/test_utils.py::test_slugify": "static"}
    callees = {c["node"]["id"]: c for c in body["callees"]}
    assert callees[f"{UTILS}::normalize"]["provenance"] == "static"
    inferred = [c for c in body["callees"] if c["provenance"] == "inferred"]
    assert inferred and all("reason" in c for c in inferred)
    for c in body["callers"] + body["callees"]:
        assert c["edge_id"].startswith("e:") and c["site"]["file"]


def test_node_details_unencoded_slashes_and_children(api):
    status, body = api.get("/api/node/python:app/models.py::Circle")
    assert status == 200
    assert {c["name"] for c in body["children"]} == {"__init__", "square", "area", "describe"}


def test_node_details_imports(api):
    _, body = api.get(f"/api/node/{q('python:app/main.py')}")
    assert {i["node"]["id"] for i in body["imports"]} >= {"python:app/models.py", UTILS, "python:<external>::json"}


def test_unknown_node(api):
    assert api.get("/api/node/python:zzz")[0] == 404


# ------------------------------------------------------------------ file edges


def test_file_edges_and_pair(api):
    status, body = api.get("/api/file-edges")
    assert status == 200
    _, doc = api.get("/api/graph")
    by_id = {edge_id(e): e for e in doc["edges"]}
    for agg in body["edges"]:
        assert agg["count"] == len(agg["underlying"]) > 0
        for u in agg["underlying"]:
            assert u["edge_id"] in by_id and by_id[u["edge_id"]]["kind"] == agg["kind"]
    status, pair = api.get(f"/api/file-edges/{q('python:app/main.py')}/{q('python:app/models.py')}")
    assert status == 200
    kinds = {e["kind"]: e for e in pair["edges"]}
    assert kinds["imports"]["style"] == "static"
    assert kinds["calls"]["style"] == "mixed"
    assert kinds["calls"]["provenance"] == {"static": 1, "inferred": 1, "observed": 0}
    assert api.get(f"/api/file-edges/{q('python:app/main.py')}/{q(UTILS + '::slugify')}")[0] == 404


# ------------------------------------------------------------------ source


def test_source_whole_file_and_range(api):
    status, body = api.get("/api/source?path=app/utils.py")
    assert status == 200 and body["language"] == "python" and body["total_lines"] == 9
    assert body["text"].startswith('"""Same-file calls')
    status, body = api.get("/api/source?path=app/utils.py&start=4&end=5")
    assert status == 200
    assert body["text"] == "def normalize(text: str) -> str:\n    return text.strip().lower()"
    assert (body["start"], body["end"]) == (4, 5)


@pytest.mark.parametrize(
    "path, status",
    [
        ("../outside/secret.py", 403),
        ("..%2Foutside%2Fsecret.py", 403),
        ("app/../../outside/secret.py", 403),
        ("..\\outside\\secret.py", 403),
        ("/etc/passwd", 403),
        ("C:/Windows/win.ini", 403),
        (".env", 403),
        (".git/config", 403),
        ("logo.png", 415),
        ("latin1.txt", 415),
        ("big.txt", 413),
        ("app/missing.py", 404),
        ("app", 400),
        ("", 400),
    ],
)
def test_source_rejections(api, path, status):
    code, body = api.get(f"/api/source?path={path}")
    assert code == status, body
    assert body["error"]["message"]


def test_source_bad_ranges(api):
    assert api.get("/api/source?path=app/utils.py&start=0")[0] == 400
    assert api.get("/api/source?path=app/utils.py&start=5&end=4")[0] == 400
    assert api.get("/api/source?path=app/utils.py&start=99")[0] == 400
    assert api.get("/api/source?path=app/utils.py&start=x")[0] == 400


def test_symlink_escape_rejected(api, project):
    _, _, links = project
    if not links:
        pytest.skip("cannot create symlinks or junctions on this machine")
    for link in links:
        code, body = api.get(f"/api/source?path={link}")
        assert code == 403, (link, body)
        assert "outside the project root" in body["error"]["message"]


def test_files_listing(api, project):
    status, body = api.get("/api/files")
    assert status == 200
    paths = {f["path"]: f for f in body["files"]}
    assert paths["app/utils.py"]["in_graph"] and paths["app/utils.py"]["node_id"] == UTILS
    assert not paths["logo.png"]["in_graph"]
    assert ".env" not in paths and not any(p.startswith("jdir") or p == "link.py" for p in paths)


# ------------------------------------------------------------------ hardening


def test_rejects_foreign_host_header(api):
    code, body = api.get("/api/health", headers={"Host": "evil.example:80"})
    assert code == 403 and body["error"]["code"] == "bad_host"
    assert api.get("/api/health", headers={"Host": f"localhost:{api.port}"})[0] == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_read_only(api, method):
    assert api.request("/api/health", method=method)[0] == 405


def test_security_headers(api):
    import urllib.request

    with urllib.request.urlopen(api.base + "/api/health") as resp:
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers.get("access-control-allow-origin") is None
