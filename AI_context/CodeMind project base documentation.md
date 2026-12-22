# CodeMind: project base documentation

Dec 19, 2026 · @Ajay kumar T A

## 1. Product definition

**CodeMind is a language-independent code intelligence tool that turns a repository into a live, interactive map of its structure, logic and execution. It extracts the focused context an AI agent needs for a given problem, and lets the agent investigate, edit and test the real code, so that developers and AI agents can understand and debug complex codebases together.**

CodeMind is one product with one name and four capabilities, started by one command:

- **Understand:** analyses the repository and keeps a live visual map of files, functions and relationships.
- **Investigate:** maps errors and stack traces to the functions involved and overlays what actually ran.
- **Supply context:** builds a focused slice for an AI agent and lets it retrieve full source on demand.
- **Act:** the agent edits the workspace and runs tests; the developer reviews the evidence in the workspace.

The developer runs one command inside a cloned or freshly generated project:

```
cd my-project
codemind start
```

The CLI detects languages, builds the graph, starts a local server and prints the address of the workspace. The map is never drawn by hand and is kept current by file watching.

## 2. Problem, goals and principles

Developers and AI agents both struggle to see which parts of a large codebase matter for a given bug. IDEs show files, not relationships; agents are either given too little context (unsafe edits) or the whole repository (wasted tokens and attention).

**Goals**

- One-command analysis of a repository in Python, Go, Rust, C.
- A live, interactive map of files, functions and relationships that updates as code changes.
- Error-to-function mapping: a stack trace or message lands on the right nodes.
- Focused context for an AI agent, with full source retrievable on demand.
- An agent that can edit the real workspace and run tests, with results visible in the UI.

**Non-goals for the POC**

- Production-grade support for every language.
- IDE extension (the core stays reusable for one later).
- Large benchmarks, token-cost optimisation, multi-model comparison, advanced caching.
- Automated evaluation of repair quality.

**Design principles**

1. **Language-independent core.** All languages map to one intermediate representation (IR); adding a language means adding an adapter.
2. **Three kinds of truth, kept apart.** Code structure (what exists), execution behaviour (what ran), agent context (what this problem needs) are different things. The UI never blends them silently.
3. **Provenance on every edge.** Each relationship is marked confirmed (static), inferred (AI or heuristic) or observed (runtime), so the map cannot mislead.
4. **Automatic and live.** The developer never builds the map; file watching and incremental updates are fundamental.
5. **Slices guide, they do not restrict.** The agent always keeps access to the original repository and never edits code it has only seen as a placeholder.
6. **Explicit execution.** Opening the visualisation never runs repository code; debugging requires a deliberate developer action.

## 3. How the two directions were merged

The idea began with a question about how to improve debugging, which led to a visual mind map of the code, called CodeMind or CodeMap. While exploring it, a second question arose: why AI agents over-use tokens, and how to fix that. The answer became a context engine that supplies only the relevant code. The two directions are one product under one name. The combined description keeps the visual workspace and language-independent architecture of the first and adds the context engine and agent integration of the second.

| Area | Context-engine description | Visual-workspace description | Resolution |
| --- | --- | --- | --- |
| Primary purpose | Help AI agents understand code | Help developers see code | Both: the map is the shared intelligence layer for developer and agent |
| Naming and CLI | `codemind start` | `codemind start` | Product is CodeMind, CLI is `codemind`; one name and one command for the whole product |
| Language scope | Python first | Go, Rust, C, Python static analysis | Python end to end first, then Go, then Rust and C |
| Analysis stack | AST, call graph, dependencies | Tree-sitter, LSP, common IR | Tree-sitter plus LSP feeding a common IR |
| Visualisation | Live code mind map | Three modes (application, function, runtime) | Three modes, drill-down rather than one giant graph |
| Context extraction | Trace-based slice plus retrieval | Not covered | Added as the context engine |
| AI integration | Central | Not a core component | Added as the agent integration layer |
| Editing and testing | Agent edits workspace, runs tests | Visual debugging only | Added; results shown in the workspace |
| Runtime debugging | Stack traces, execution paths | DAP, Delve, GDB, debugpy | DAP-based, Python and Go first |
| Architecture | Local web app with CLI launcher | CLI plus local workspace | Same thing: local web app launched by CLI |

The existing trace-mind implementation is reused for parsing and tracing wherever possible; the POC does not rebuild it.

## 4. Users and workflows

Two users share one workspace: the **developer**, who explores and validates, and the **AI agent**, who investigates and edits. The developer stays in control of every execution and every accepted change.

**Workflow A: understand a project**

1. Clone or generate a repository.
2. Run `codemind start`.
3. The CLI detects languages, frameworks, project structure and available analysis capabilities.
4. The indexing engine extracts functions, symbols, dependencies and call relationships.
5. The CLI starts the local workspace and prints the local address.
6. The developer explores the application map and drills down from the project-level map to a module-level map and then to an individual function’s control flow.
7. Selecting a function expands its internal logic, dependencies and callers.
8. Selecting any graph node opens the corresponding source location in Source Explorer.
9. The map updates when files change, without restarting CodeMind.

**Workflow B: debug a reported error**

1. The developer pastes an error message or stack trace, or selects a function.
2. Error analysis and localisation: the tool parses the stack trace, resolves file paths, line numbers and function names, and matches them against the code graph to find likely affected functions and call paths. Each match is labelled with its certainty.
3. The context engine builds a small initial slice: the error location, the relevant function and its callers, immediate dependencies, imports and constants, and related graph relationships, all with source references. The slice is an investigation aid, not the agent’s only source of truth.
4. The agent investigates and requests more through tools: complete function bodies, more callers and callees, imports, constants, related files and configuration, tests and project instructions. It keeps access to the real repository.
5. The agent explains its findings, names the suspected root cause and proposes a code change. The workspace is not modified at this stage.
6. The developer reviews and approves the proposed source changes. The agent then applies them, runs the reproduction and relevant tests, and the workspace shows the execution evidence and updates the graph. A passing test is recorded as verification evidence, not as proof that every bug is resolved.

**Mapping certainty.** A stack frame with file and line gives a direct source mapping. A function name without a line gives a symbol-based mapping. A plain error message gives AI-assisted candidate localisation. Only direct mappings are shown as the confirmed source of an error; the rest are shown as candidates.

**Workflow C: runtime investigation**

1. The developer chooses Debug on a node. CodeMind finds its source location and offers to set a breakpoint. The developer confirms the run command or picks a detected project configuration, for example `codemind debug -- python app.py`.
2. CodeMind launches the project through the matching debugger adapter and captures function entry and exit, execution order, variable values at available inspection points, exceptions, stack frames and breakpoint hits.
3. CodeMind correlates these events with the static graph and highlights executed nodes and paths in the map, marking each node as executed, breakpoint hit or not reached.
4. The developer can pause, resume, step into, step over and inspect variables.

**Limits.** Runtime execution shows only the paths taken in that session; it does not show that every branch has been tested. Variable inspection depends on the debugger and language, so runtime visibility is not identical across Go, Rust, C and Python.

| Function | State in the map |
| --- | --- |
| `main()` | Running |
| `process_order()` | Executed |
| `validate_inventory()` | Executed |
| `process_payment()` | Breakpoint hit |
| `confirm_order()` | Not reached |

Illustrative runtime session, not actual execution results.

## 5. System architecture

The core is a pipeline: adapters turn each language into one graph, three engines work on it, and two consumers read the results.

*Diagram: Every language feeds one graph that the workspace and the agent both read (architecture · 5 layers, 2 consumers)*

The developer and the agent read the same graph. Edits the agent makes land in the real files, so the watcher re-analyses them and the map reflects the change.

| Component | Responsibility |
| --- | --- |
| Language adapters | Parse each file, resolve symbols, emit IR nodes and edges |
| Common graph IR | Single language-independent model with edge provenance |
| Graph and watcher | Build, query and incrementally patch the graph; re-index files changed by developers or the agent |
| Runtime engine | Launch under a debugger, normalise trace events into observed edges |
| Context engine | Error mapping, slices, on-demand retrieval, edit-safety checks |
| Workspace UI | Three visualization modes, source explorer, debugger and agent panels |
| Agent engine | Investigates errors, retrieves more context through MCP tools, proposes fixes and runs tests |

**How the three workflows connect.** All three workflows use one shared code model: a language-independent graph with source references. Workflow A (understand) builds it, Workflow B (investigate) uses it to localise and fix an issue, and Workflow C (debug) enriches it with runtime observations. When the agent or the developer changes a file, the watcher re-indexes the affected files and updates the graph. Each runtime observation is tied to the exact code revision that produced it.

## 6. Common graph IR

Every adapter emits the same JSON graph, so the context engine, UI and agent layer never depend on a language. Each edge carries provenance, which is what keeps the map honest.

**Node kinds:** `module`, `file`, `function`, `class`, `variable`, `branch`, `loop`, `external`.

**Edge kinds:** `contains`, `calls`, `imports`, `reads`, `writes`, `returns_to`, `raises`.

| Provenance | Meaning | Source | UI treatment |
| --- | --- | --- | --- |
| `static` | Confirmed from syntax and resolved symbols | Tree-sitter plus LSP | Solid line |
| `inferred` | Suggested by heuristics or AI (dynamic dispatch, reflection, macros) | Heuristics, agent | Dashed line, labelled |
| `observed` | Seen during a real run | DAP traces | Highlighted with hit count |

```json
{
  "schema_version": "0.1",
  "project": { "root": ".", "languages": ["python"] },
  "nodes": [
    {
      "id": "py:server/tools.py::create_folder",
      "kind": "function",
      "language": "python",
      "name": "create_folder",
      "file": "server/tools.py",
      "range": { "start": [42, 0], "end": [67, 0] },
      "signature": "create_folder(name, folder_id)",
      "entry_point": false
    }
  ],
  "edges": [
    {
      "from": "py:server/tools.py::create_folder",
      "to": "py:server/validators.py::validate_create_folder",
      "kind": "calls",
      "provenance": "static",
      "site": { "file": "server/tools.py", "line": 48 }
    }
  ]
}
```

The file and function names above are illustrative; the real values come from analysing the FOSSology MCP repository.

Ids are stable across re-analysis (`language:path::qualified_name`), so file watching can patch the graph incrementally instead of rebuilding it.

## 7. Language adapters

Each language is an adapter behind one interface, so a new language never touches the core. Three layers cooperate, and none is enough alone: Tree-sitter gives syntax structure, a language server resolves what symbols refer to, and a debugger shows what actually ran. A parser alone cannot settle dynamic dispatch, reflection, macros or indirect calls; those become `inferred` edges until a run confirms them.

**Adapter interface (language-neutral sketch)**

| Method | Purpose |
| --- | --- |
| `detect(root)` | Does this project contain the language, and which build or run files exist? |
| `parse(file)` | Tree-sitter syntax tree to IR nodes (functions, classes, branches, loops) |
| `resolve(graph)` | Ask the language server for definitions and references; emit `calls` and `imports` edges |
| `entry_points(graph)` | Mark mains, handlers, CLI commands, tests |
| `run_spec(root)` | Suggest a launch command; the developer confirms |
| `debug_adapter(spec)` | Start the matching DAP debugger and normalise trace events |

**Support matrix**

| Language | Static analysis | Runtime debugging | Phase |
| --- | --- | --- | --- |
| Python | Tree-sitter plus Pyright | debugpy | POC 0.1 (end to end first) |
| Go | Tree-sitter plus gopls | Delve | POC 0.1 (static), runtime next |
| Rust | Tree-sitter plus rust-analyzer | GDB or LLDB | Static 0.1, runtime 0.2 |
| C and C++ | Tree-sitter plus clangd | GDB or LLDB | Static 0.1, runtime 0.2 |
| JavaScript | Tree-sitter plus TypeScript tooling | Node inspector | Later |
| Java | Tree-sitter plus Java language server | Java debug adapter | Later |

## 8. Context engine

The context engine decides what an agent sees. The earlier slicing experiment showed that a three-function slice is not enough to edit a whole source file safely, so context is supplied in two layers.

| Layer | Content | When |
| --- | --- | --- |
| Initial context | Small trace-based slice: functions on the error path, signatures, source references | Handed to the agent at the start |
| On-demand context | Complete functions, constants, imports, callers, callees and dependencies | Retrieved by the agent before it edits |

**Rules**

- The agent never replaces an unseen implementation with a placeholder.
- The original repository stays available; the slice guides the investigation and never restricts it.
- Every item in the context carries a source reference (file and line range) and an edge provenance.
- Before an edit, the engine checks that the agent has retrieved the full function, its imports and the constants it uses.

**Why three different sets exist.** For one bug, the call graph may link 40 functions, a runtime trace may show 6 executed, and the context engine may select 10 plus their dependencies. These are different questions, so the workspace shows them as separate overlays rather than one merged answer.

**Error-to-function mapping.** Stack frames map to nodes by file and line range; plain error messages map by symbol search, with the match confidence shown. Unmatched frames are listed, not guessed.

## 9. Visualization

The workspace never shows everything at once. It starts with the application map and lets the developer drill into a function, then into its execution.

| Mode | Analysis type | Shows | Enter by |
| --- | --- | --- | --- |
| 1. Application map | Static | Modules, files, functions, dependencies, relationships | Default view |
| 2. Function workflow | Logic | Inputs, calls, conditions, loops, return values | Select and expand a function |
| 3. Runtime execution map | Live debugging | Executed functions, sequence, variable values, exceptions, failed conditions | Choose Debug on a node |

**Workspace panels**

- **Code Map:** React Flow graph of functions and dependencies, filterable by language, file and provenance.
- **Execution Flow:** conditions and branches of the selected function.
- **Source Explorer:** click a node to open its code; click a line to find its node.
- **Live Debugger:** trace, variables and errors, mapped back to nodes.
- **Agent panel:** the context the agent received, what it retrieved, its edits and test results.

**Overlays.** Static, inferred and observed edges use distinct line styles. A separate overlay highlights the agent’s context set, so the developer can see exactly what the agent was given.

**Live updates.** A file watcher re-parses changed files and patches the graph; the UI animates only the changed nodes.

## 10. Agent integration and runtime debugging

**Agent integration.** The engine exposes its capabilities as tools an AI agent can call, so any agent that speaks the same protocol can use them (an MCP server is the likely first form).

| Tool | Returns |
| --- | --- |
| `get_map(scope)` | Graph subset for a file, function or directory |
| `map_error(trace)` | Matching nodes, call path, match confidence |
| `get_slice(node, depth)` | Initial trace-based slice with source references |
| `get_function(node)` | Complete source of a function, with imports and constants it uses |
| `get_callers(node)` / `get_callees(node)` | Neighbours with edge provenance |
| `run_tests(selector)` | Test results shown in the workspace |
| `run_repro(cmd)` | Reproduction output; requires developer approval |

The agent edits the real workspace files. Every edit and test run is recorded in the Agent panel so the developer can review the evidence.

**Runtime debugging.** Debuggers connect through the Debug Adapter Protocol (DAP) so the UI sees one event format. Python uses debugpy and Go uses Delve in the POC; Rust and C follow with GDB or LLDB. Trace events become `observed` edges and node hit counts.

**Launching.** The tool detects common configurations but never guesses silently; where detection is ambiguous the developer supplies the command:

```
codemind debug -- cargo run
codemind debug -- go run .
codemind debug -- python app.py
codemind debug -- ./my_c_program
```

## 11. CLI, security and repository layout

**Commands**

| Command | Behaviour |
| --- | --- |
| `codemind start [path]` | Detect languages, index, build graph, start workspace on a runtime-assigned port |
| `codemind debug -- <cmd>` | Run the command under the matching debugger and overlay the trace |
| `codemind analyze [path] --json` | Write the IR graph without starting the UI |
| `codemind serve-agent` | Expose context tools to an AI agent |

Expected start-up output:

```
✓ Project detected
✓ Languages identified
✓ Source files indexed
✓ Functions extracted
✓ Dependency graph generated
✓ Visual workspace ready

Open http://localhost:<port>
```

The CLI assigns the port at runtime and binds to localhost only.

**Security rules**

- Analysis is read-only and never executes repository code.
- Running, debugging or testing requires an explicit developer action and a visible command.
- The agent’s `run_repro` and `run_tests` calls are shown for approval in the Agent panel.
- Nothing is uploaded; the workspace and all analysis stay on the local machine.

**Proposed repository structure**

```
codemind/
├── cli/                 # launcher, project detection, orchestration
├── core/
│   ├── ir/              # graph schema and validation
│   ├── graph/           # build, patch, query
│   ├── context/         # slicing, retrieval, edit-safety checks
│   └── watcher/         # file watching, incremental updates
├── adapters/
│   ├── python/          # tree-sitter + Pyright, debugpy
│   ├── go/
│   ├── rust/
│   └── c/
├── runtime/             # DAP client, trace normalisation
├── agent/               # tool server, edit and test recording
├── ui/                  # React Flow workspace
├── schemas/             # JSON schema for the IR
├── examples/            # sample projects per language
└── docs/
```

## 12. Technology stack

| Layer | Technology | Responsibility |
| --- | --- | --- |
| CLI | Rust or Go (final choice open; Python acceptable for the POC) | Project detection and orchestration |
| Parsing | Tree-sitter | Multi-language syntax extraction |
| Semantic analysis | Language servers (Pyright, gopls, rust-analyzer, clangd) | Definitions, references, symbol resolution |
| Intermediate representation | Custom JSON graph with JSON Schema | Language-independent code model |
| Runtime debugging | Debug Adapter Protocol | One debugger protocol for all languages |
| Debuggers | debugpy, Delve, GDB, LLDB | Python, Go, Rust and C runtime inspection |
| Context engine | Existing trace-mind implementation, extended | Slicing and retrieval |
| Agent interface | MCP server | Context tools for any compatible agent |
| Visualization | React Flow | Interactive graph and workflow |
| Local server | HTTP plus WebSocket on localhost | Serves the UI and pushes live graph updates |

**POC shortcut.** Reuse trace-mind for parsing and tracing. Time goes to the end-to-end workflow, not to a new parser.

## 13. POC scope and milestones

The POC is a working developer tool, not a research prototype: Python works end to end before any other language is added.

The product is designed for universal language support, but the first build separates intended capabilities from implemented ones. Supporting four languages at the parser level is different from supporting four complete debugger integrations, so the universal architecture is kept without delaying the first working demonstration. Runtime debugging is implemented incrementally, starting with Python, and full runtime support across all languages is left to later iterations.

| Priority | Feature | Implementation |
| --- | --- | --- |
| P0 | CLI launcher | `codemind start` |
| P0 | Repository analysis | Python first |
| P0 | Code graph | Functions, files, call relationships with provenance |
| P0 | Visual mind map | React Flow |
| P0 | Function selection | Expand callers, callees and internal logic |
| P0 | Error-to-function mapping | Stack trace and message to nodes |
| P0 | Context extraction | Trace-based slice plus on-demand retrieval |
| P0 | AI agent integration | Agent receives context and tools |
| P0 | Workspace editing and testing | Real edits, reproduction and test runs shown in UI |
| P1 | Live file watching | Incremental graph updates |
| P1 | Go adapter | Static analysis, then Delve debugging |
| P2 | Rust and C adapters | Static analysis |
| P2 | Advanced runtime visualisation | Full DAP integration, variable and data-flow views |

**Milestones (in order; dates to be set by the team)**

1. **M1, graph core:** IR schema, Python adapter, `codemind analyze` writes a valid graph for the FOSSology MCP repository.
2. **M2, workspace:** `codemind start` serves the application map with source navigation.
3. **M3, context:** error-to-function mapping, initial slice and on-demand retrieval.
4. **M4, agent loop:** agent tools, workspace edits, test execution, Agent panel.
5. **M5, live and debug:** file watching, Python runtime overlay with debugpy.
6. **M6, second language:** Go static analysis, then Delve.
7. **Release 0.2:** Rust and C runtime debugging, variable and data-flow views, cross-language dependencies.

**Exit criteria for the POC:** one command analyses the repository, the map is interactive, a stack trace maps to the right functions, the agent works from focused context and retrieves full source before editing, and test results are visible in the workspace.

## 14. Demonstration scenario

The team demo uses the FOSSology MCP repository, a real Python codebase, and shows accurate debugging and context extraction. A successful fix is not required, because the expected behaviour for `folder_id=-1` has not been established.

1. Open the repository with `codemind start`.
2. Show the automatically generated code map.
3. Select `create_folder`.
4. Show the call path through `validate_create_folder` and `_validate_folder_id`.
5. Provide the `folder_id=-1` error.
6. Show how the context engine extracts the initial slice and maps the error to functions.
7. Let the AI agent investigate; show the dependencies and full source files it retrieves.
8. Let the agent run the reproduction and explain its findings, with results visible in the Agent panel.

**What the demo proves:** one-command analysis, an interactive map, error-to-function mapping, focused context with on-demand retrieval, and agent work against the real workspace.

## 15. Risks, postponed items and open questions

| Risk | Mitigation |
| --- | --- |
| Static call graphs miss dynamic dispatch, reflection, macros and indirect calls | Mark such edges `inferred`; confirm with runtime traces |
| Slices too small for safe edits | Two-layer context; completeness check before every edit |
| Giant, unreadable graphs | Drill-down modes, filters, context overlay |
| Compilers and runtimes differ per language | Adapter interface; Python first, one language at a time |
| Running untrusted repository code | Explicit developer action; commands shown before they run |
| Time limit for the POC | Reuse trace-mind; postpone benchmarks and polish |

**Postponed**

- Large-scale benchmark experiments and token-cost optimisation.
- Multi-model comparisons and advanced caching.
- Full support for every language and production IDE integration.
- Automated repair-quality evaluation.

**Open questions**

- [ ] Implementation language of the CLI and core: Rust, Go or Python?
- [ ] Which agent runs first in the demo, and is the MCP server its interface?
- [ ] How much of trace-mind is reused as is versus wrapped behind the adapter interface?
- [ ] Confirm the repository and package name (working name: CodeMind).
- [ ] What does the team expect `folder_id=-1` to do, so a fix can be validated later?
