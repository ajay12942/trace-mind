"""Keep the frontend's test fixtures in sync with what the server really returns.

The TypeScript projection tests compare against these files, so a change in
the analyzer or the server that is not reflected in the fixtures fails here.
Regenerate with:  CODEMIND_UPDATE_FIXTURES=1 pytest codemind/tests/test_frontend_fixtures.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from codemind.tests.conftest import EXAMPLE
from codemind.tests.server_utils import serve

FIXTURES = Path(__file__).resolve().parents[1] / "web" / "frontend" / "src" / "__fixtures__"


def _normalise(doc: dict) -> dict:
    if "project" in doc:
        doc["project"]["root"] = "<root>"
    return doc


def test_fixtures_match_server(tmp_path):
    with serve(EXAMPLE, tmp_path) as client:
        current = {
            "example-graph.json": _normalise(client.get("/api/graph")[1]),
            "example-file-edges.json": client.get("/api/file-edges")[1],
        }
    if os.environ.get("CODEMIND_UPDATE_FIXTURES"):
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, doc in current.items():
            (FIXTURES / name).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for name, doc in current.items():
        path = FIXTURES / name
        assert path.is_file(), f"missing fixture {name}; run with CODEMIND_UPDATE_FIXTURES=1"
        assert json.loads(path.read_text("utf-8")) == doc, f"{name} is stale; run with CODEMIND_UPDATE_FIXTURES=1"
