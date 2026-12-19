"""Cross-check the map's TypeScript projection against the Rust aggregation.

For each project, the real server (`codemind-server`) is started and its
/api/graph and /api/file-edges responses are saved. The TypeScript suite
src/graph/crosscheck.test.ts then projects the same graph to file level and
must reproduce, field for field: the file-level relationships, aggregated
counts, provenance breakdown, static/inferred/mixed style and underlying edge
ids. If the two ever diverge, the map could look right while misrepresenting
the code, so this fails.

Projects: the Phase 1 example, a crafted mixed-provenance project, the
generated 300-file project, and the FOSSology MCP repository when present.
Skipped when Node or the frontend's node_modules are missing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from codemind.examples.generate_large import generate
from codemind.tests.conftest import EXAMPLE, write_tree
from codemind.tests.server_utils import serve
from codemind.tests.test_aggregation import FILES as CRAFTED, FOSSOLOGY

INFERRED_ONLY = {
    "d.py": "class Engine:\n    def ignite_engine(self):\n        return 1\n",
    "c.py": "import d\n\n\ndef start(x):\n    return x.ignite_engine()\n",
}

FRONTEND = Path(__file__).resolve().parents[1] / "web" / "frontend"
NPX = shutil.which("npx")

pytestmark = pytest.mark.skipif(
    NPX is None or not (FRONTEND / "node_modules" / "vitest").is_dir(),
    reason="Node.js and the frontend's node_modules are needed (npm install in codemind/web/frontend)",
)


def _capture(name: str, root: Path, out: Path, tmp: Path) -> dict:
    tmp.mkdir(parents=True, exist_ok=True)
    with serve(root, tmp) as client:
        status_g, graph = client.get("/api/graph")
        status_f, file_edges = client.get("/api/file-edges")
    assert status_g == 200 and status_f == 200
    (out / f"{name}-graph.json").write_text(json.dumps(graph), encoding="utf-8")
    (out / f"{name}-file-edges.json").write_text(json.dumps(file_edges), encoding="utf-8")
    return file_edges


def test_typescript_projection_matches_rust_aggregation(tmp_path):
    out = tmp_path / "pairs"
    out.mkdir()
    projects = {
        "example": EXAMPLE,
        "crafted": write_tree(tmp_path / "crafted", CRAFTED),
        # c.py -> d.py calls edge that is inferred only (unknown receiver, name match)
        "inferredonly": write_tree(tmp_path / "inferredonly", INFERRED_ONLY),
    }
    large = tmp_path / "large"
    generate(large, files=300, seed=7)
    projects["large300"] = large
    if FOSSOLOGY.is_dir():
        projects["fossology"] = FOSSOLOGY

    summary = {}
    for name, root in projects.items():
        fe = _capture(name, root, out, tmp_path / f"srv-{name}")
        styles = {s: sum(1 for e in fe["edges"] if e["style"] == s) for s in ("static", "mixed", "inferred")}
        summary[name] = (fe["totals"]["aggregated_edges"], fe["totals"]["underlying_edges"], styles)
    # The comparison is only meaningful if the graphs exercise every style.
    assert sum(s[2]["mixed"] for s in summary.values()) > 0
    assert sum(s[2]["inferred"] for s in summary.values()) > 0
    assert sum(s[2]["static"] for s in summary.values()) > 0

    env = {**os.environ, "CODEMIND_CROSSCHECK_DIR": str(out)}
    proc = subprocess.run(
        [NPX, "vitest", "run", "src/graph/crosscheck.test.ts", "--reporter=verbose"],
        cwd=FRONTEND, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        shell=os.name == "nt",
    )
    report = proc.stdout + proc.stderr
    print(summary)
    print(report[-4000:].encode("ascii", "replace").decode("ascii"))
    assert proc.returncode == 0, report[-6000:]
    for name in projects:
        assert name in report, f"{name} was not compared"
