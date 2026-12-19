# Full repository context vs code-sliced context: IDE agent experiment

Run on 2026-12-19. Raw evidence is in [../code_slicing_experiment_evidence/](../code_slicing_experiment_evidence/).

## Summary

- **No run changed any code.** All six agents reproduced the crash and concluded that rejecting `-1` is intended validation, with no requirement saying what else it should do. This scenario therefore **cannot compare repair quality**. It compares the cost of diagnosing that there is nothing to fix.
- The slice cut main-model **total tokens by 19.1%** (mean of 3 runs each), mostly in the first request.
- The slice runs used **more output tokens (+20.7%), one more model request and one more tool call** each.
- **Cost did not clearly follow tokens.** With a warm cache, the main model cost about 30% *more* with the slice. Including a background Haiku call, the slice was about 5% cheaper.

## 1. Objective

Compare full-source context with call-graph-slice context for an agent that can read and edit a workspace and run commands.

## 2. Repository

| Item | Value |
|---|---|
| Subject | `fossology_mcp/` (Python): `__init__.py`, `server.py`, `validators.py`, `fossology_client.py`; 36,700 characters |
| Git commit / status | **None: not a git repository.** Baseline fixed by SHA-256 hashes (`baseline_sha256.txt`, `original_repo_sha256.txt`) |
| Tests / build | No test suite or build step. `compileall` used as the static check |
| Slicer | trace-mind `parser.py` (tree-sitter and networkx call graph, calls matched by bare name) and `tracer.py` (traceback filtered to graph nodes, up to 3 callers) |
| Slicer version | Commit `780d134` **plus uncommitted local changes** |
| Original files | Unchanged; hashes verified after the runs. All work was done on copies |

## 3. Model and agent configuration

| Item | Value |
|---|---|
| Agent | Claude Code 2.1.197, headless (`claude -p`). Same agent engine as the VS Code extension, but not the extension's chat panel |
| Model | `claude-sonnet-5-5`, effort `medium`. Temperature not configurable |
| Tools | Read, Edit, Write, Grep, Glob, Bash (Python commands pre-approved) |
| Isolation | New session per run; no user settings, MCP servers, skills or auto memory |
| Python | 3.12.10; httpx 0.28.1, mcp 1.28.1, pydantic 2.13.4 (from `uv.lock`). The project `.venv` was unusable, so a temporary one was built |

No Gemini calls were made.

## 4. Method

1. Added `_crash_repro.py`, which calls `server.create_folder(parent_folder_id=-1, folder_name="demo")`, to a copy of the package. It reproduced the `ValueError` (`baseline_repro.txt`).
2. Ran the real `tracemind.cli trace` on a second copy. The slice is the source of the three lineage functions taken from the CLI's HTML output (`context_slice.txt`).
3. Ran A (full source) and B (slice) three times each, in the order A1 B1 B2 A2 A3 B3. The working copy was recreated from the baseline before every run, at the same path.
4. Both conditions got the same task text, followed by their own context (`runs/*/prompt.txt`). The task included: "If the bug cannot legitimately be fixed from the supplied requirements, report that instead of inventing expected behaviour." This sentence may have encouraged the no-change outcome.
5. After each run: reproduction script, `compileall`, and a 7-item behaviour check the agents never saw (`check_behaviour.py`).

The slice was: `server.py:create_folder` → `validators.py:validate_create_folder` → `validators.py:_validate_folder_id` (1,571 characters). It leaves out sibling helpers, constants and the API client.

## 5. Full repository results (A)

| Metric | A1 | A2 | A3 |
|---|---:|---:|---:|
| First-request input tokens | 25,767 | 25,767 | 25,767 |
| Total input tokens | 52,380 | 52,380 | 52,380 |
| of which uncached + cache write | 14,433 | 6 | 6 |
| of which cache read | 37,947 | 52,374 | 52,374 |
| Output tokens | 728 | 685 | 750 |
| Total tokens | 53,108 | 53,065 | 53,130 |
| Model requests / tool calls | 2 / 1 | 2 / 1 | 2 / 1 |
| Session time (s) | 20.9 | 29.2 | 34.9 |

Each run issued one command (list the folder, show the repro script, run it) and then answered. No source file already in context was read again.

## 6. Code-sliced results (B)

| Metric | B1 | B2 | B3 |
|---|---:|---:|---:|
| First-request input tokens | 13,169 | 13,169 | 13,169 |
| Total input tokens | 41,600 | 42,595 | 42,051 |
| of which uncached + cache write | 2,224 | 1,376 | 1,694 |
| of which cache read | 39,376 | 41,219 | 40,357 |
| Output tokens | 866 | 921 | 824 |
| Total tokens | 42,466 | 43,516 | 42,875 |
| Model requests / tool calls | 3 / 2 | 3 / 2 | 3 / 2 |
| Session time (s) | 23.0 | 25.0 | 31.1 |

Each run did the same first command, then **searched the other source files** for any meaning of `-1` or a root folder before concluding.

## 7. Token comparison

Reduction = (A − B) / A. Negative means B used more. Token figures are API-reported; percentages and means are calculated.

| Metric (main model) | A1 | B1 | Reduction, run 1 | A mean | B mean | Reduction, means |
|---|---:|---:|---:|---:|---:|---:|
| First-request input | 25,767 | 13,169 | 48.9% | 25,767 | 13,169 | 48.9% |
| Total input | 52,380 | 41,600 | 20.6% | 52,380 | 42,082 | 19.7% |
| Output | 728 | 866 | −19.0% | 721 | 870 | −20.7% |
| Total | 53,108 | 42,466 | 20.0% | 53,101 | 42,952 | 19.1% |

- **Context difference:** 12,598 tokens between the first requests (calculated). The remaining ~13k in B's first request is mostly agent system prompt and tool definitions, plus the task and slice.
- **Background Haiku call:** each run also made one, with 10,818 input tokens in A and 1,109 in B (14–16 output). Its purpose was not logged; it looks like session titling. Including it, mean total tokens were 63,934 (A) and 44,076 (B), a 31.1% reduction.

### Cost (API list-price estimate reported by the CLI, USD)

| | A1 | A2 | A3 | B1 | B2 | B3 |
|---|---:|---:|---:|---:|---:|---:|
| Sonnet | 0.1089 | 0.0260 | 0.0270 | 0.0381 | 0.0344 | 0.0346 |
| Haiku | 0.0109 | 0.0109 | 0.0109 | 0.0012 | 0.0012 | 0.0012 |
| Total | 0.1198 | 0.0369 | 0.0379 | 0.0393 | 0.0356 | 0.0358 |

A1 paid to write the full source into the cache; A2 and A3 reused it. A setup smoke test had already cached the system prompt and tools before A1.

- **Cold start:** A1 cost about 3× B1.
- **Warm cache (runs 2 and 3):** Sonnet cost was A 0.0265 vs B 0.0345 (B +30%). With Haiku, A 0.0374 vs B 0.0357 (B −5%).

### Dependency retrieval, editing and testing

| | A | B1 | B2 | B3 |
|---|---:|---:|---:|---:|
| Tokens in the extra request that followed the search (input + output) | none | 14,832 | 15,876 | 15,298 |
| New tokens cached by that request (search result and preceding turn) | none | 373 | 1,368 | 824 |
| Editing tokens | 0 | 0 | 0 | 0 |
| Test-suite tokens | none (no tests) | none | none | none |

## 8. Code modifications

| Metric | A (each run) | B (each run) |
|---|---:|---:|
| Files modified | 0 | 0 |
| Lines added / deleted | 0 / 0 | 0 / 0 |
| Edit operations | 0 | 0 |
| Placeholders or fabricated code | none | none |
| Unrelated files changed | none | none |

All `changes.diff` files are empty.

## 9. Tool interactions

| | A | B |
|---|---|---|
| Shell commands | 1 | 2 (B2: 1 command and 1 Grep call) |
| Full source files read from disk | repro script only | repro script only |
| Cross-file searches | 0 | 1 |
| Redundant retrieval of supplied code | none seen | none seen (searches could also match supplied lines) |
| Permission denials | 0 | 0 |

## 10. Functional correctness

| Check | All 6 runs |
|---|---|
| Reproduction script | **Still raises `ValueError`** (exit 1), as the code is unchanged |
| `compileall` | Pass |
| Held-out behaviour check | 7/7 pass, same as baseline |
| Integration tests | Not available (none exist; a live FOSSology server would be needed) |
| Repair performed | **No** |

**Quality of the answers (my reading, not a blind grading):** all six correctly identified the repro's `-1` argument as the source and declined to invent behaviour. All asked what `-1` should mean or suggested using a real ID from `list_folders`. A1, A2, A3 and B2 also noted that the message says `folder_id` for the `parent_folder_id` argument.

## 11. Git diff analysis

Not a git repository, so baseline and final files were compared with Python `difflib`. There are no differences.

## 12. Limitations

- **The scenario is not a real bug**, so repair success, edit quality and test-driven debugging were not measured.
- **Tiny codebase.** The full source adds only about 12.6k tokens over the slice, less than the agent's fixed overhead. Results may differ greatly on a large repository.
- **Three runs per condition**, one scenario, one model. No statistical claim.
- **Cache effects** depend on run order and timing, which makes cost the least stable measure.
- **Slice preparation cost** (running the program to get a traceback) is not counted. It uses no model tokens.
- Headless agent, not the VS Code panel; token counts there may differ.
- Per-phase token figures are attributed by request; the API does not label phases.

## 13. Findings

1. For this task, slicing reduced total tokens by about 19% on the main model but did not change the outcome.
2. The smaller context was partly offset: the agent needed an extra request to check that nothing outside the slice gave `-1` a meaning.
3. Fewer tokens did not reliably mean lower cost, because cached full source is cheap to re-read.
4. Whether slicing helps repair quality is **still open**. Testing it needs a scenario with a real defect and a test that defines correct behaviour, ideally in a larger codebase where the fix may lie outside the traceback.
