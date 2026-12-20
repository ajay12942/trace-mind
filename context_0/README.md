# context_0: archived prototype and outputs

This folder keeps early work that is no longer part of CodeMind. Nothing in `codemind/` depends on it, and it is not installed by `pip install -e .`.

| Path | What it is |
| --- | --- |
| `src/tracemind/` | The original trace-mind prototype: a tree-sitter call graph, crash tracer and Mermaid mind map. Superseded by `codemind/`. |
| `sample_buggy_repo/` | A 3-file app that crashes on purpose (`main.py` → `auth.py` → `db.py`), used by the prototype. |
| `requirements.txt` | The prototype's dependencies. CodeMind's dependencies are in the root `pyproject.toml`. |
| `outputs/foss.json` | A graph produced by `codemind analyze` on the FOSSology MCP repository. |
| `outputs/sample.json` | A graph produced by `codemind analyze` on `codemind/examples/sample_app`. |

## Running the prototype (optional)

From the repository root, in a separate virtual environment:

```bash
pip install -r context_0/requirements.txt
PYTHONPATH=context_0/src python -m tracemind.cli graph
```

Expected: the printed graph contains `main.py:main -> auth.py:login_user -> db.py:fetch_profile`.
