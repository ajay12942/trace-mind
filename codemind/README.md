# CodeMind

- **Phase 1, graph core**: `codemind analyze` turns a repository into a deterministic, language-independent
  JSON graph of its files, classes, functions, module variables, imports, calls and reads.
- **Phase 2, workspace**: `codemind start` serves the application map and source explorer on 127.0.0.1.
- **Phase 3, context engine**: `codemind map-error` / `codemind slice` and the workspace **Error panel** map
  a traceback or error message to the functions it comes from, saying how sure each match is, and build a
  small, budgeted code slice around it. API reference: [docs/phase3-context-engine.md](docs/phase3-context-engine.md).

A Python adapter ships today; the core knows nothing about Python. Everything is read-only: source files
are parsed with tree-sitter, never imported or executed, and only files inside the project root are served.

## Install

```bash
python -m venv .venv && . .venv/Scripts/activate   # Windows; use .venv/bin/activate elsewhere
pip install -e ".[dev]"                             # from the trace-mind repo root
pytest codemind/tests                               # 211 tests (1 skipped on Windows: symlinks)
```

Requires Python 3.11+. Dependencies: `tree-sitter`, `tree-sitter-language-pack`, `jsonschema`.
The workspace server is Rust (`codemind/server`, `cargo test --release`); the frontend is React
(`codemind/web/frontend`, `npm test`, `npm run build` writes `codemind/web/static`).

## Analyze

```bash
codemind analyze [path] [--json] [-o graph.json]
```

- `path` defaults to the current directory; output defaults to stdout.
- A summary goes to stderr:

```
codemind: languages: python
codemind: files indexed: 5   functions: 11   classes: 1   externals: 14
codemind: edges: 39  (static 32, inferred 7, observed 0)  calls 21  contains 12  imports 6
codemind: entry points: 2
```

- Exit codes: `0` ok, `1` no supported source files, `2` bad path or arguments,
  `3` internal error (generated graph failed validation; output is not written).

## Workspace

```bash
codemind start [path] [--port N] [--no-open]
```

Builds the graph, then serves the map and source explorer at `http://127.0.0.1:<port>`. It also starts the
context engine worker that the Error panel uses. If the worker can't start, the map still works and the
panel says the engine is unavailable.

## Map an error (Phase 3)

```bash
codemind map-error <file|-> [--root PATH] [--json]
codemind slice <node-id|file|-> [--root PATH] [--depth 0-3] [--max-functions 1-100] [--max-lines 20-5000] [--json]
```

- The input is a pasted Python traceback, a function name (`Circle.area`), or a plain error message.
- Each match carries a **certainty**:
  - `direct`: a traceback frame whose file and line fall inside the function, with the names agreeing.
  - `symbol`: only a name was usable.
  - `candidate`: a text search over the message, scored. It is never presented as the confirmed source.
  - `selected`: you picked the node.
- Frames in the stdlib, site-packages, virtualenvs or `<frozen …>` are marked external and never mapped.
- The call path between frames uses only existing `calls` edges; a missing link is shown as a gap.
- `slice` gathers the error lines, the call path, callers, callees, the constants the functions read and the
  import statements they use, within the budget. Every item names the graph edge that brought it in, and
  anything cut by the budget is listed.
- Exit code `4`: the input was read, but nothing could be mapped.

```
$ codemind slice tests/fixtures/traces/sample_app_direct.txt --root examples/sample_app --max-functions 4
slice: 15 items, 4 functions, 45 lines, 5 cut
  error_location  error_location           app/models.py:9-15  app/models.py::Circle.square  [direct]
  function        call_path,focus,callee   app/models.py:10-12  app/models.py::Circle.square  [direct]  via calls (static)
  import          import                   app/main.py:3-3    via reads (static)
  cut (max_functions): node:python:app/main.py::main
  …
```

The same engine backs `POST /api/error`, `POST /api/slice` and `POST /api/readiness`, plus
`GET /api/function|callers|callees|related/{id}` and `GET /api/session/{id}` for on-demand retrieval with a
session log. The readiness check reports whether a session has seen the whole function, its imports and its
constants (and whether any of them changed on disk since).

### Error panel tour

1. Run `codemind start <project>` and open the **Error** tab in the left sidebar.
2. Paste a traceback and click **Map error**. The panel lists the exception, then every frame with its badge
   (`direct`, `external · stdlib`, …) and any warning such as "resolved by file name only". The files involved
   expand on the map, matched functions get a ring and badge, and the call path is drawn as thick purple edges.
3. Tick **Show slice overlay** to tint every slice item and its relationships on the map. This layer has its own
   toggle; switching it off leaves the mapping visible.
4. Click a frame, a match or a slice item to open it in the source view with its lines marked.
5. Paste a plain message instead, and the results are listed as `candidate · <score>` with dashed outlines.
   The panel states that they come from a text search and aren't confirmed sources.

Screenshots: [docs/screenshots/phase3/](docs/screenshots/phase3/).

## Output excerpt (`codemind/examples/sample_app`)

```json
{
  "from": "python:app/main.py::build_report",
  "kind": "calls",
  "provenance": "static",
  "site": {"file": "app/main.py", "line": 12},
  "to": "python:app/utils.py::slugify"
},
{
  "from": "python:app/main.py::dispatch",
  "kind": "calls",
  "metadata": {"callee": "ACTIONS[action]", "reason": "dispatch_table"},
  "provenance": "inferred",
  "site": {"file": "app/main.py", "line": 24},
  "to": "python:app/main.py::build_report"
},
{
  "entry_point": false,
  "file": "app/models.py",
  "id": "python:app/models.py::Circle.area",
  "kind": "function",
  "language": "python",
  "name": "area",
  "range": {"end": [15, 49], "start": [14, 4]},
  "signature": "def area(self) -> float"
}
```

## Schema in brief (`codemind/schemas/graph.schema.json`, v0.1)

```
{ schema_version: "0.1",
  project: { root, languages[] },
  nodes:   [ { id, kind, language, name, file, range, signature, entry_point, metadata? } ],
  edges:   [ { from, to, kind, provenance, site{file,line}|null, metadata? } ] }
```

| | |
|---|---|
| node kinds | `module file function class variable branch loop external` (emitted: file, function, class, variable, external; `variable` = module-level assignment, since Phase 3) |
| edge kinds | `contains calls imports reads writes returns_to raises` (emitted: contains, calls, imports, reads; `reads` = function uses a module variable or an imported name, `metadata.via` + `import_line`, since Phase 3) |
| provenance | `static` confirmed from syntax + resolved symbols · `inferred` heuristic/unresolved · `observed` runtime (never emitted yet) |
| ids | `language:relative/path.py[::qualified.name]`; nested defs use Python qualnames (`outer.<locals>.inner`); a repeated qualname gets `#2`, `#3`; externals are `python:<external>::os.path.join` |
| positions | lines 1-based, columns 0-based in Unicode code points, end exclusive; decorated defs include decorators |

Validation (`codemind.core.ir.validate.validate_graph`) adds rules JSON Schema
can't express: unique ids, every edge endpoint exists, canonical sort order.

Every inferred edge carries `metadata.reason`: `local_value`, `unknown_receiver`,
`name_match`, `receiver_type_from_assignment`, `dispatch_table`, `reflection`,
`ambiguous_binding`, `overridable_method`, `super_multiple_bases`,
`unresolved_import`, `unbound_name`, `star_import`, `dynamic_callee`.

Entry points carry `metadata.entry_reason`: `main_block`, `cli_command`
(`@x.command`/`@x.group`), `mcp_handler` (`@x.tool`/`@x.resource`/`@x.prompt`),
`test`, `console_script` (from `pyproject.toml`).

## Layout

```
codemind/
  cli/              argparse entry point (analyze, start, map-error, slice)
  core/ir/          node/edge model, JSON serialisation, validation
  core/graph/       builder (drives adapters), queries
  core/context/     Phase 3 engine: mapping, slice, retrieval, sessions, worker
  adapters/base.py  LanguageAdapter: detect / parse / resolve / entry_points
                    + parse_trace / external_frame / tokens (Phase 3, optional)
  adapters/python/  tree-sitter extraction, scope-aware resolution, trace parser, tokens
  server/           Rust workspace server (axum), spawns the context worker
  web/frontend/     React map + Error panel; web/static is the built bundle
  schemas/          graph.schema.json
  examples/         sample_app used by tests
  tests/            incl. fixtures/traces (all constructed, see its README)
```
