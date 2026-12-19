# CodeMind — Phase 1: graph core

`codemind analyze` turns a repository into a deterministic, language-independent
JSON graph of its files, classes, functions, imports and calls. Phase 1 ships a
Python adapter; the core knows nothing about Python.

Analysis is read-only: source files are parsed with tree-sitter, never imported
or executed.

## Install

```bash
python -m venv .venv && . .venv/Scripts/activate   # Windows; use .venv/bin/activate elsewhere
pip install -e ".[dev]"                             # from the trace-mind repo root
pytest                                              # 55 tests
```

Requires Python 3.11+. Dependencies: `tree-sitter`, `tree-sitter-language-pack`, `jsonschema`.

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
| node kinds | `module file function class variable branch loop external` (Phase 1 emits file, function, class, external) |
| edge kinds | `contains calls imports reads writes returns_to raises` (Phase 1 emits contains, calls, imports) |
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
  cli/              argparse entry point (codemind analyze)
  core/ir/          node/edge model, JSON serialisation, validation
  core/graph/       builder (drives adapters), queries
  adapters/base.py  LanguageAdapter: detect / parse / resolve / entry_points
  adapters/python/  tree-sitter extraction + scope-aware resolution
  schemas/          graph.schema.json
  examples/         sample_app used by tests
  tests/
```
