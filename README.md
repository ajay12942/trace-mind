# trace-mind

Prune a crash's error lineage into a visual mind map.

## Context 0 status

- [x] **Step 1** — `sample_buggy_repo/`: a 3-file app that crashes on purpose
      (`main.py` → `auth.py` → `db.py`, `TypeError: ... 'NoneType' + 'str'`).
- [x] **Step 2** — `parser.py`: static call graph via tree-sitter + networkx.
- [x] **Step 3** — `tracer.py` + `visualizer.py`: catch the crash, slice the
      lineage, render a Mermaid mind map (`mindmap.md`, crash node in red).
- [ ] **Step 4** — `agent.py`: hand the slice to an LLM for root-cause.

## Setup (Windows / PowerShell)

```powershell
cd trace-mind
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Run Step 2

```powershell
$env:PYTHONPATH = "src"
python -m tracemind.cli graph
```

Expected: the printed graph contains the path
`main.py:main -> auth.py:login_user -> db.py:fetch_profile`.

## Run Step 3

```powershell
$env:PYTHONPATH = "src"
python -m tracemind.cli trace
```

Runs the target, captures the crash, slices the lineage, and writes
`mindmap.md` — a Mermaid flowchart of the exact crash path with the crash node
highlighted in red (unrelated helpers like `resolve_user_id` / `run_query` are
dropped).
