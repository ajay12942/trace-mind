from __future__ import annotations

from pathlib import Path

import pytest

from codemind.adapters.python import PythonAdapter
from codemind.core.graph.builder import build_graph

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample_app"


def analyze_tree(root: Path) -> dict:
    graph, _ = build_graph(root, [PythonAdapter()])
    return graph.to_json()


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


@pytest.fixture(scope="session")
def example_doc() -> dict:
    return analyze_tree(EXAMPLE)


@pytest.fixture
def tree(tmp_path):
    """Build a throwaway project and return its graph: tree({'a.py': '...'})."""

    def make(files: dict[str, str]) -> dict:
        return analyze_tree(write_tree(tmp_path, files))

    return make


def edges(doc: dict, kind: str | None = None, frm: str | None = None, to: str | None = None) -> list[dict]:
    return [
        e for e in doc["edges"]
        if (kind is None or e["kind"] == kind) and (frm is None or e["from"] == frm) and (to is None or e["to"] == to)
    ]


def node(doc: dict, nid: str) -> dict:
    found = [n for n in doc["nodes"] if n["id"] == nid]
    assert found, f"missing node {nid}"
    return found[0]
