# Phase 3 — Context engine: API reference

Status: **implemented**. This started as the approved contract. Where the implementation
differs from the draft, this file now describes what was built, and the
[changes from the approved draft](#12-changes-from-the-approved-draft) are listed at the end.

Conventions used throughout:

- Lines are 1-based. A `ref` is `{"file": <rel POSIX path>, "start": <line>, "end": <line>}`
  with `end` **inclusive**, because people read line ranges (the graph's `range`
  keeps its own exclusive-column form).
- Every list in every output has a fixed, documented sort order.
- Node ids, edge kinds and provenance are copied verbatim from the Phase 1 graph.
  No output contains a node or an edge that isn't in the graph.

---

## 1. Architecture

```
browser ──HTTP──▶ codemind-server (Rust, 127.0.0.1)
                    │  existing GET routes (graph, source, files)
                    │  new routes ──JSON lines over a pipe──▶ python -m codemind.core.context.worker
                    │                                            │ loads graph.json + adapters
CLI (map-error, slice) ─────────────── calls the same engine ───┘ reads source text only
```

- The engine lives in Python (`codemind/core/context/`). Trace formats and
  token extraction stay in the adapters, so nothing about Python leaks into
  the core or into Rust.
- `codemind start` already writes `graph.json` to a temp dir and launches the
  Rust server. It also passes `--engine-python <sys.executable>`. The server starts one
  worker (`python -m codemind.core.context.worker --graph graph.json`), waits for its
  `{"ready": true}` line, sends one request at a time (newline-delimited JSON
  `{"op": …, "args": {…}}` → `{"status": N, "body": {…}}`), and kills it on shutdown.
  Session logs live in the worker's memory. `/api/health` reports `context_engine: true|false`.
- If the worker isn't available, the new routes return `503 engine_unavailable`
  and the Phase 2 workspace keeps working.

## 2. Graph additions (Python adapter)

Same schema (`0.1`). Both kinds already exist in the schema; Phase 1 just didn't emit them.

**`variable` nodes**: one per name bound by a plain or annotated assignment at module level.

```json
{"id": "python:app/main.py::ACTIONS", "kind": "variable", "name": "ACTIONS",
 "file": "app/main.py", "range": {"start": [21, 0], "end": [21, 34]},
 "signature": "ACTIONS = {\"report\": build_report}", "entry_point": false,
 "metadata": {"constant_style": true, "assignments": 1}}
```

- `range` covers the first module-level assignment statement. `assignments`
  counts module-level assignments, so a reassigned name is visible.
- `constant_style` is true for UPPER_CASE names. Every module-level variable is
  emitted, not only UPPER_CASE ones: a function that reads `logger` or `_client`
  needs that definition just as much as one that reads `MAX_SIZE`.
- Not emitted: names bound by `def`/`class`/`import`, loop or `with` targets,
  tuple unpacking at module level (Phase 3 limit), or anything inside functions.
- Each variable gets a `contains` edge from its file.

**`reads` edges**: one per (function, used binding), with the site of the first reference.

| what the function references | edge | provenance | metadata |
|---|---|---|---|
| a module variable in its own file (not shadowed locally) | function → variable | static | `{"via": "module_variable"}` |
| a name brought in by `from m import X` where X is a variable in m | function → variable in m | static | `{"via": "import", "import_line": N}` |
| any other name bound by an import statement in its file (module, class, function, external) | function → the node the `imports` edge already points at | same as that `imports` edge | `{"via": "import", "import_line": N}` |

`import_line` names the import statement, so "which imports does this function
use" comes from graph edges alone. Imports inside the function body are already
part of the function's own source and need no edge.

**A variable is a `reads` owner too.** The names its defining statement (the node's own range)
loads give the same rows as above, from the variable instead of a function:

```python
from mcp.server.fastmcp import FastMCP   # line 20
mcp = FastMCP("fossology")               # variable mcp  --reads(via import, import_line 20)--> the import target
def main():
    mcp.run()                             # main --reads(via module_variable)--> mcp
```

So "what does `main` need" reaches line 20 through `mcp`, using graph edges only. Names bound
inside the statement by a `lambda` parameter or a comprehension target aren't reads; a variable
never reads itself; later reassignments (outside the node's range) aren't followed; names of
functions or classes in the same module aren't recorded (as for functions).

`imports` edges gain `metadata.end_line` when the statement spans more than one line,
so the full statement can be retrieved.

The map's file-level aggregation (Rust and TypeScript) ignores `reads` (counted in
`totals.reads` / `dropped.reads`), so the collapsed Phase 2 map is unchanged. When a file is
expanded, its `variable` nodes are shown inside it with a `VARIABLE` tag, so that constants in a
slice have something to light up.

## 3. Adapter interface additions

```python
# codemind/adapters/base.py

@dataclass(frozen=True)
class TraceFrame:
    index: int               # position in the printed trace, 0 = first printed (outermost call)
    chain: int               # 0 = final exception; 1, 2… = earlier "During handling…"/"direct cause" blocks
    raw: str                 # the frame's header line, verbatim
    file: str | None         # path exactly as written in the trace
    line: int | None
    function: str | None     # e.g. "create_folder", "<module>", "<lambda>"
    code: str | None = None  # the source line the trace printed under the header, if any
    scope: str = "function"  # function | module | anonymous | unknown, set by the adapter so the
                             # core never has to know names like "<module>" or "<listcomp>"

@dataclass(frozen=True)
class ParsedTrace:
    language: str
    frames: tuple[TraceFrame, ...]          # in printed order, all chains, earliest chain first
    exception_type: str | None              # of the final exception
    exception_message: str | None
    chained: tuple[tuple[str | None, str | None], ...] = ()  # (type, message) of earlier chains, outermost first

@dataclass(frozen=True)
class Token:
    kind: Literal["identifier", "string"]
    text: str                # for f-strings: literal parts joined with PLACEHOLDER where a placeholder was;
                             # implicitly concatenated literals ("a" "b") are joined into one token
    line: int

PLACEHOLDER = "\u0000"

class LanguageAdapter(ABC):
    ...existing four methods...

    def parse_trace(self, text: str) -> ParsedTrace | None:
        """Parse this language's stack-trace format. Return None if `text` is not one.
        Never raises on malformed input. Default: None."""

    def external_frame(self, path: str, root: Path) -> str | None:
        """Why a trace path is outside the project ("stdlib", "site-packages",
        "virtualenv", "frozen", "generated"), or None if it may be project code.
        Default: None."""

    def tokens(self, file: SourceFile) -> list[Token]:
        """Identifiers and string literals in a file, for candidate search,
        sorted by (line, kind, text). Default: []."""
```

They're plain (not abstract) methods with safe defaults, so a future adapter
that doesn't support traces still loads.

Python implementation:

- Handles `Traceback (most recent call last):` blocks; `File "…", line N, in f`
  headers; the printed source line and the `^^^^` marker lines (3.11+); `[Previous line repeated N more times]`;
  chained blocks; `ExcType: message` including multi-line messages and dotted
  types (`requests.exceptions.HTTPError`); `ExceptionGroup` (`| ` prefixed) frames
  are flattened in printed order; log prefixes before `Traceback` (timestamps, logger names) are tolerated.
  A lone `ExcType: message` line with no frames parses as a trace with no frames, which the engine
  then treats as a message (candidate search). Never raises.
- `external_frame`: `<frozen …>`, `<string>`, `<stdin>` → `frozen`/`generated`;
  any path segment `site-packages` or `dist-packages` → `site-packages`;
  a path under a directory containing `pyvenv.cfg`, or segments `.venv`/`venv`/`env` → `virtualenv`;
  `…/lib/pythonX.Y/…` or `…\Lib\…` of a Python install (not under the project root) → `stdlib`.

## 4. Error-to-function mapping

### Input

```json
POST /api/error
{"text": "<traceback, name or message>"}      // or
{"node": "python:fossology_mcp/server.py::create_folder"}
```

How `text` is read, in order:
1. Some adapter's `parse_trace` returns frames → **traceback** mode.
2. The trimmed text is one identifier or dotted name (`create_folder`,
   `validators._validate_folder_id`, `Circle.area`) → **symbol** mode.
3. Otherwise → **message** mode (candidate search).

### Frame resolution

1. `external_frame` says external → `status: "external"`, never mapped.
2. Path inside the root (absolute, after normalising `\` and case on Windows) → that file.
3. Otherwise **suffix match**: compare path segments from the end against every file node; the
   longest match wins, and it needs at least the file name plus one directory, or just the file
   name if only one project file has that name. `resolved_by` is `suffix` (≥ 2 segments) or
   `suffix_basename` (file name only), and the latter adds the frame warning
   `resolved_by_file_name_only`, which the panel shows under the frame. A tie for longest →
   `unmatched`, reason `ambiguous_path`, with the tied files listed.
4. No match → `unmatched`, reason `file_not_in_project`, then try **symbol** on
   the frame's function name (a frame with an unusable file is "name only").

### Certainty levels

| level | when | target |
|---|---|---|
| `direct` | resolved file + line inside a function's range, **and** the frame's function name equals that function's name (or the frame says `<lambda>`/`<listcomp>`/`<dictcomp>`/`<setcomp>`/`<genexpr>`) | innermost function containing the line |
| `direct` | resolved file + line, frame says `<module>`, line outside every function | the file node (`scope: "module"`) |
| `symbol` | only a name is usable; matched by qualified name, then by simple name | every match; more than one → all listed, none preferred |
| `candidate` | plain message; deterministic search | ranked, every one labelled candidate with a score |
| `selected` | `{"node": …}` input; the developer chose it | that node |

Stale or mismatched frames are never upgraded:

- Line inside function `g` but the frame says `f` → no `direct`. Try `symbol` for `f`, limited
  to that file; record `warning: "name_line_mismatch"`. If no `f` there → `unmatched`.
- Line outside every function but the frame names a function → the same: `symbol` within that file, or `unmatched` with reason `line_outside_function`.

### Candidate scoring (message mode)

Search terms come from the message: quoted strings, identifiers (length ≥ 3,
minus a short stop-list such as `the`, `must`, `got`, `error`), and numbers dropped.
Each function in the graph is scored against the adapter's tokens inside its range:

| evidence | points |
|---|---|
| `string_literal`: a string literal in the function occurs in the message (f-string placeholders match anything) | 6 |
| `string_literal_words`: otherwise, ≥ 60 % of a literal's words occur in the message | 3 |
| `name`: function simple name equals a term | 5 |
| `qualified_name_part`: a term is part of the function's qualified name | 2 |
| `identifier`: identifier inside the function equals a term (per distinct term) | 1 |

Only the best literal counts. `score = points / (13 + number of distinct terms)`, rounded to 3
decimals, in [0, 1]; 13 = 6 + 5 + 2 is the most the fixed evidence can give. Results with
score > 0, top 10, sorted by (score desc, node id asc). Only the first 4,000 characters of a message
are searched. The exception type alone (`ValueError`) is never a search term.

### Output

Real output of `codemind map-error tests/fixtures/traces/fossology_create_folder.txt --root fossology_mcp --json`,
shortened (keys are sorted in the actual output):

```json
{
  "engine_version": "0.1",
  "input": {"mode": "traceback", "language": "python"},
  "exception": {"type": "ValueError",
                "message": "'folder_id' must be a positive integer, got -1.",
                "chained": []},
  "frames": [
    {"index": 0, "chain": 0, "raw": "File \"/usr/lib/python3.12/asyncio/runners.py\", line 118, in run",
     "file": "/usr/lib/python3.12/asyncio/runners.py", "line": 118, "function": "run",
     "code": "return self._loop.run_until_complete(task)", "scope": "function",
     "status": "external", "external_reason": "stdlib", "resolved_file": null, "resolved_by": null,
     "matches": [], "certainty": null, "warnings": []},
    {"index": 2, "chain": 0, "raw": "File \"/srv/trace-mind/fossology_mcp/server.py\", line 164, in create_folder",
     "file": "/srv/trace-mind/fossology_mcp/server.py", "line": 164, "function": "create_folder",
     "code": "parent_folder_id, folder_name, folder_description = validate_create_folder(", "scope": "function",
     "status": "mapped", "external_reason": null, "resolved_file": "server.py", "resolved_by": "suffix_basename",
     "matches": ["python:server.py::create_folder"], "certainty": "direct",
     "warnings": ["resolved_by_file_name_only"]}
  ],
  "matches": [
    {"node": "python:server.py::create_folder", "kind": "function", "name": "create_folder",
     "certainty": "direct", "score": null,
     "ref": {"file": "server.py", "start": 147, "end": 169},
     "evidence": [{"type": "frame", "frame": 2, "file": "server.py", "line": 164}],
     "warnings": []}
  ],
  "unmatched": [],
  "call_path": {
    "steps": [
      {"from": "python:server.py::create_folder",
       "to": "python:validators.py::validate_create_folder",
       "frames": [2, 3],
       "edge": {"from": "python:server.py::create_folder", "to": "python:validators.py::validate_create_folder",
                "kind": "calls", "provenance": "static", "site": {"file": "server.py", "line": 164}}}
    ],
    "gaps": []
  }
}
```

A frame's `matches` is a list of node ids (empty, one, or several when a name-only frame is
ambiguous). A gap looks like `{"from": …, "to": …, "frames": [i, j], "reason": "no_edge_in_graph" | "external_between" | "unmapped_between"}`.
An `unmatched` entry is `{"frame": i, "reason": …, "file", "line", "function"}` for frames, or
`{"query": …, "reason": "no_function_named"}` for symbol input.

- `frames`: printed order. `matches`: one entry per distinct node, ordered by first
  evidence (frame order) for traceback mode, then (score desc, id) for candidates.
- `call_path` is computed only between consecutive **mapped** frames of the same chain.
  Each step is an existing `calls` edge from the caller's function to the callee's, picked as:
  the edge whose `site.line` equals the caller frame's line, else a static edge, else an
  inferred one; ties by edge sort key. No edge → a `gap` (the path is shown broken, not invented).
  Consecutive frames with an external frame in between are a gap with reason `external_between`.
  A node input or symbol/candidate results produce no call path.

## 5. Initial slice

### Input

```json
POST /api/slice
{"mapping": <output of /api/error>, "session": "s1",
 "depth": 1, "max_functions": 12, "max_lines": 300}
// or {"text": "<traceback, name or message>", ...}   (mapped first, then sliced)
// or {"node": "<id>", ...}
```

Exactly one of `mapping`, `text` and `node` is required. A supplied `mapping` isn't trusted: every
node id, edge and frame in it is re-checked against the graph (`validate_mapping`) and the request
fails with `400` if anything doesn't exist, so a client can't slip an invented node into a slice.

Defaults: `depth` 1 (0–3), `max_functions` 12 (1–100), `max_lines` 300 (20–5000).
Focus nodes: all `direct`, `symbol` and `selected` matches; for candidates, the top 3 only.

### What goes in, in priority order

1. `error_location`: for each direct frame, innermost frame first, the frame line with 3 lines above and below (text included).
2. `call_path`: functions on `call_path.steps` (signature + ref), innermost first (where the error was
   raised), so a tight budget cuts the outer end of the path, not the function that raised.
3. `focus`: the matched functions themselves (signature + ref).
4. `caller`: direct callers of focus functions (`calls` edges into them); deeper levels up to `depth`.
5. `callee`: project functions the focus functions call (`calls` edges out), up to `depth`.
6. `constant`: module variables the call-path and focus functions read (`reads`, via `module_variable` or
   import-of-variable), then the variables those constants' definitions read, transitively: the assignment
   statement text.
7. `import`: import statements those functions use, and import statements the constants above use
   (from `reads.metadata.import_line`, in the reader's file): the statement text.

For 6 and 7, `via` is the `reads` edge that brought the item in (its `from` is the function or the
constant), and `depth` counts the hops from the function: 1 for its own reads, 2 for what one of its
constants reads, and so on.

Within the caller/callee groups: depth asc, static before inferred, node id asc; constants and imports by
(file, line). One node appears once; if it
qualifies for several reasons it keeps every reason (`reason` is a list) and sits in its highest group.

External callees (`python:<external>::json.dumps`) aren't items, because they have no source in
the project. They're listed by id in `external_dependencies`.

### Budget

- `max_functions` counts items whose node is a function (call path, focus, caller, callee).
- `max_lines` counts lines of text the slice actually carries: error excerpts, signatures, and
  constant/import statements. Function bodies aren't carried (they're references), so they don't count.
- Items are added in priority order, and the first item that doesn't fit stops its group. Lower
  groups still get a chance (a small import can fit after a large caller was cut), but every cut item is reported.

### Output

```json
{
  "engine_version": "0.1",
  "focus": ["python:fossology_mcp/validators.py::_validate_folder_id"],
  "params": {"depth": 1, "max_functions": 12, "max_lines": 300},
  "items": [
    {"key": "error_location:fossology_mcp/validators.py:88",
     "kind": "error_location", "node": "python:fossology_mcp/validators.py::_validate_folder_id",
     "reason": ["error_location"], "certainty": "direct",
     "ref": {"file": "fossology_mcp/validators.py", "start": 85, "end": 91},
     "text": "…7 lines…", "highlight_line": 88,
     "via": null, "depth": 0, "lines": 7},
    {"key": "function:python:fossology_mcp/validators.py::validate_create_folder",
     "kind": "function", "node": "python:fossology_mcp/validators.py::validate_create_folder",
     "reason": ["call_path", "caller"], "certainty": null,
     "signature": "def validate_create_folder(parent_folder_id: int, folder_name: str, folder_description: str)",
     "ref": {"file": "fossology_mcp/validators.py", "start": 116, "end": 125},
     "via": {"from": "python:fossology_mcp/validators.py::validate_create_folder",
             "to": "python:fossology_mcp/validators.py::_validate_folder_id",
             "kind": "calls", "provenance": "static",
             "site": {"file": "fossology_mcp/validators.py", "line": 121}},
     "depth": 1, "lines": 1},
    {"key": "import:fossology_mcp/server.py:20",
     "kind": "import", "node": null, "reason": ["import"],
     "ref": {"file": "fossology_mcp/server.py", "start": 20, "end": 27}, "text": "from …validators import (…)",
     "via": {"from": "python:fossology_mcp/server.py::create_folder", "to": "python:fossology_mcp/validators.py",
             "kind": "reads", "provenance": "static", "site": {"file": "fossology_mcp/server.py", "line": 164}},
     "depth": 1, "lines": 8}
  ],
  "relationships": [ /* every graph edge (calls/reads/imports) whose two ends are both items' nodes, graph sort order */ ],
  "external_dependencies": ["python:<external>::json.dumps"],
  "cut": [
    {"key": "function:python:…::upload_file", "kind": "function", "reason": ["caller"], "lines": 1, "limit": "max_functions"}
  ],
  "totals": {"functions": 4, "lines": 37, "cut": 1}
}
```

Every item has `reason`, `ref` and `via`. `via` is the exact graph edge that brought the item
in. For focus and error-location items, `via` is `null` and `certainty` says how the mapping
found them. Same input and budget give byte-identical JSON.

## 6. On-demand retrieval

Every retrieval accepts an optional `session`. With one, the response is logged
(section 7). All paths are checked against the project root exactly as `/api/source`
already does: no `..`, no symlinks out, no absolute paths.

| route | returns |
|---|---|
| `GET /api/function/{id}?session=` | `{node, kind, name, signature, ref, source, sha256, imports: [{ref, text, targets: [ids], used_by: [ids], sha256}], constants: [{node, name, ref, text, used_by: [ids], sha256}]}`. Works for functions, methods and classes. `source` is the complete text of the node's range, decorators included. `imports` and `constants` are exactly those found through its `reads` edges, followed through every constant reached (what a constant's definition reads is needed too), ordered by ref. `used_by` names the readers: the function itself, or a constant (for `main` → `mcp` → `from mcp.server.fastmcp import FastMCP`, the import's `used_by` is `[…::mcp]`). |
| `GET /api/callers/{id}?session=` | `{node, callers: [{node, kind, name, signature, ref, edges: [{kind, provenance, site, metadata}]}]}` (`calls` edges into id; externals have `ref: null`) |
| `GET /api/callees/{id}?session=` | the same shape for `calls` edges out of id, under `callees` |
| `GET /api/source?path=&start=&end=&session=` | the existing Phase 2 route (this is `get_file`); `session` added |
| `GET /api/related/{id}?session=` | `{node, tests: [{node, ref, evidence: "calls_edge" \| "name_reference", lines: [n]}], instructions: [{path, size}]}` |

`related.tests`: functions the Phase 1 graph marks `entry_reason: test` that have a `calls` edge to
the node (`calls_edge`), or whose tokens include the node's simple name as an identifier
(`name_reference`, lines listed). `instructions`: files at the root or one level down named
`README*`, `CONTRIBUTING*`, `AGENTS.md` or `CLAUDE.md` (no symlinks), sorted by path, as `{path, size}`.
Their content comes from `/api/source`. `.github/copilot-instructions.md` was dropped from the list
because `/api/source` refuses hidden paths, so the engine couldn't serve what it listed.

`/api/source` with a `session` goes through the engine (same root, `..`, symlink and hidden-path rules as
the Rust route) so the served range is logged; without `session` it's the unchanged Phase 2 route.

Errors: `404 not_found` for an unknown id or session, `400 bad_request` for an id that isn't a function or
class (for `/api/function`) or for bad arguments, `403 forbidden` for paths outside the root,
`413 too_large` for bodies over 256 KiB, `503 engine_unavailable` when the worker isn't running. Every error
body is `{"error": {"code": …, "message": …}}`.

## 7. Session log and edit readiness

- A session is a client-chosen id matching `^[A-Za-z0-9_-]{1,64}$`, created on first use.
  The server keeps at most 32 sessions in memory and evicts the least recently used.
  The log is gone when `codemind start` exits.
- `GET /api/session/{id}` returns `{session, entries}`: entries `{seq, op, node, ref, sha256, covers_text}`,
  in order. `op` is one of `slice`, `function`, `function.import`, `function.constant`, `callers`,
  `callees`, `related`, `file`. Slice items are logged as `op: "slice"` with the item's ref; only
  `error_location`, `constant` and `import` items carry text and count as coverage. Function items carry
  only a signature, so a slice never covers a function body.
- Coverage is tracked per file as line intervals, with the file's sha256 at the time it was served.

```json
POST /api/readiness   {"session": "s1", "node": "python:…::create_folder"}
→ {"node": "…", "ready": false,
   "required": [
     {"what": "function", "node": "python:…::create_folder", "ref": {"file": "…/server.py", "start": 147, "end": 176}},
     {"what": "import",   "node": null, "ref": {"file": "…/server.py", "start": 20, "end": 27},
      "targets": ["…"], "used_by": ["python:…::create_folder"]},
     {"what": "constant", "node": "python:…::MAX_NAME", "ref": {"file": "…/validators.py", "start": 30, "end": 30},
      "used_by": ["python:…::create_folder"]}
   ],
   "missing": [ /* the subset of required not fully covered, same order */ ],
   "stale": [ /* required refs that were served, but the file's sha256 has changed since */ ]}
```

`ready` is true only when `missing` and `stale` are both empty. A requirement counts as covered when
every line of its ref was served in this session, by `/api/function` or by `/api/source` ranges, in
any combination. `required` is ordered function, then imports, then constants, each by ref.
Requirements are the same set `/api/function` returns, so they include the imports and constants that
the function's constants depend on; `used_by` says through which constant each one is needed.

## 8. CLI

```
codemind map-error <file|-> [--root PATH] [--json]
codemind slice <node-id|error-file|-> [--root PATH] [--depth N] [--max-functions N] [--max-lines N] [--json]
```

- `--root` defaults to the current directory. The graph is built in memory, exactly as `analyze` does
  (`--graph FILE` is not needed and not offered: the root is always re-analysed so the graph and the source agree).
- `slice` treats its argument as a node id if it matches one in the graph, else as a file, `-` = stdin.
- Without `--json`: a short human summary (frames with certainty, unmatched, call path; or the slice items).
- Exit codes as in Phase 1, plus `4` when the input parsed but nothing could be mapped.

## 9. HTTP rules for the new POST routes

The server stays read-only towards the project: POST is only used to send a query body. It's
allowed on exactly `/api/error`, `/api/slice` and `/api/readiness`, and only with
`Content-Type: application/json` (so a cross-site form can't send it without a CORS preflight,
which the server never grants). It also needs an `Origin` header that's either absent or one of the
allowed hosts, and a body of at most 256 KiB. Every other route stays GET/HEAD only.

## 10. Workspace: Error panel

Screenshots: [`screenshots/phase3/`](screenshots/phase3/) (`sample-*` on `examples/sample_app`,
`foss-*` on `fossology_mcp`): `*-direct.png` (traceback mapped, call path drawn), `*-slice-overlay.png`
(slice layer on), `*-slice-click.png` (slice item opened in the source view), `*-candidate.png`
(plain message, candidates only). They are produced by `web/frontend/scripts/error-shots.mjs`, which also
checks the behaviour and fails on any mismatch.

The original sketch:

```
┌ sidebar ─────────────────────┐
│ [Files] [Error]              │
│ ┌──────────────────────────┐ │
│ │ paste traceback / message│ │
│ └──────────────────────────┘ │
│ [Map error]        depth [1] │
│ ValueError: 'folder_id' must…│
│ Frames                       │
│  ● direct    create_folder   │  solid badge
│  ● direct    validate_create…│
│  ● direct    _validate_fold… │
│  ○ external  asyncio.run     │  grey, not clickable on the map
│ Unmatched (1)                │  red list with the reason
│ Call path  create_folder → … │
│ [x] Show slice overlay       │
│ Slice  (4 functions, 37 ln)  │
│   error_location  …:88       │
│   caller  validate_create…   │
│   cut: 1 item (max_functions)│
└──────────────────────────────┘
```

- On the map: files with mapped nodes expand automatically; mapped nodes get a ring in their certainty
  colour; call-path edges are drawn thick on top.
- Candidates use a dashed outline and the label `candidate · 0.62`, never the solid direct style.
  Symbol matches with several hits say `1 of 3 possible`.
- The slice overlay is its own layer with its own toggle: a tinted halo on slice items plus their
  `relationships` edges, independent of the call-path highlight. Switching it off leaves the mapping visible.
- Clicking any frame, match or slice item opens its ref in the source view with the line range highlighted.

## 11. Fixtures and honesty about them

- `sample_app` tracebacks: written by hand from the example sources, file header says
  "CONSTRUCTED EXAMPLE, not captured from a run".
- FOSSology MCP `folder_id = -1`: the repository holds no recorded traceback, and capturing one
  would mean running its code, which this phase may not do. The fixture is **constructed** from
  `server.py:create_folder → validators.py:validate_create_folder → _validate_folder_id`, with the
  exact message from line 88, and labelled constructed. If you can paste a real traceback from a
  run, it will be added and labelled real.
- The list with labels is in [`tests/fixtures/traces/README.md`](../tests/fixtures/traces/README.md).

## 12. Changes from the approved draft

| draft said | built | why |
|---|---|---|
| worker `codemind.engine.worker`, flag `--engine "<cmd>"` | `codemind.core.context.worker`, flag `--engine-python <exe>` | the engine lives in `core/context`; passing only the interpreter avoids shell-splitting a command line on Windows |
| frame field `match: <index>` | `matches: [node ids]` | a name-only frame can match several functions; ids are stable, indexes aren't |
| one literal rule worth 6 | `string_literal` 6 / `string_literal_words` 3 | a literal that only shares words with a message is weaker evidence than one the message contains verbatim |
| core recognises `<module>`, `<lambda>`, … | `TraceFrame.scope` set by the adapter | keeps language-specific names out of the core (hard rule) |
| imports carry `binds` | `targets` only | the targets are graph edges; bound names would have meant re-parsing in the core |
| `.github/copilot-instructions.md` in `instructions` | dropped | hidden paths aren't served by `/api/source` |
| `/api/function` for functions | functions and classes | a class in a call path (constructor call) is retrievable too |
| slice input `mapping` or `node` | also `text`; `mapping` is re-validated | one call from the CLI; and a client-supplied mapping must not inject nodes |
| variables not on the map | shown inside an expanded file | the slice overlay needs something to light up for constants |
| a function needs the imports and constants it uses | also what those constants' definitions use, transitively (`reads` edges from variables, `used_by` on each item) | `main()` reads `mcp`, and `mcp = FastMCP(...)` is meaningless without the `FastMCP` import; readiness must not pass without it |
