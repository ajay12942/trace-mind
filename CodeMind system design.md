# CodeMind: system design walkthrough

A 5–6 minute walkthrough of CodeMind's architecture, components and data flows, with links into the source code. Diagrams are Mermaid and render on GitHub and in VS Code's Markdown preview.

| Time | Section |
| --- | --- |
| 0:00–0:30 | [1. What CodeMind is, in one picture](#1-what-codemind-is-in-one-picture) |
| 0:30–2:00 | [2. Architecture: four processes, one graph](#2-architecture-four-processes-one-graph) |
| 2:00–4:30 | [3. Data flows](#3-data-flows) |
| 4:30–5:30 | [4. Design decisions and trade-offs](#4-design-decisions-and-trade-offs) |
| 5:30–6:00 | [5. Limits and what comes next](#5-limits-and-what-comes-next) |

---

## 1. What CodeMind is, in one picture

> **Talk track:** "CodeMind turns a repository into one language-independent graph. The developer sees it as a map in the browser, and an AI agent reads it through MCP tools. Both read the same graph, and nothing ever executes the analysed code."

Three rules shape every component:

1. **Read-only.** Source files are parsed, never imported or run. The graph is written to a temp folder, never into the project.
2. **Honest provenance.** Every edge is `static` (confirmed), `inferred` (guessed, with a reason) or `observed` (runtime, not built yet). Every error match carries a certainty.
3. **Language-neutral core.** Only the adapters know a language. The graph, server, context engine and UI work from the IR alone.

---

## 2. Architecture: four processes, one graph

> **Talk track:** "At runtime there are four processes. The Python CLI analyses the project and launches a Rust server. The server serves the React map and forwards context questions to a long-lived Python worker. An agent connects through a small MCP bridge that talks to the same server."

```mermaid
flowchart TB
    subgraph Clients
        DEV["Developer<br/>browser"]
        AGENT["AI agent<br/>Claude Code or any MCP client"]
    end

    subgraph P1["① CLI · Python · codemind start"]
        BUILD["Graph builder<br/>core/graph/builder.py"]
        ADAPT["Python adapter<br/>tree-sitter · extract · resolve"]
        IR["IR + validation<br/>core/ir"]
        FRESH["Manifest<br/>sha256 per file"]
    end

    subgraph P2["② Workspace server · Rust · axum · 127.0.0.1"]
        GUARD["guard middleware<br/>Host · Origin · method · auth"]
        GRAPHRS["graph.rs<br/>index · subsets · aggregation"]
        SRC["source.rs<br/>safe file reads"]
        ENG["engine.rs<br/>worker bridge"]
        UI["React map<br/>web/static"]
    end

    subgraph P3["③ Context worker · Python"]
        CE["ContextEngine<br/>mapping · slice · retrieval · sessions"]
        AS["AgentService<br/>10 tools · bundles · agent sessions · refresh"]
    end

    subgraph P4["④ MCP bridge · Python · codemind serve-agent"]
        BRIDGE["Bridge<br/>stateless, stdio only"]
    end

    REPO[("Analysed project<br/>read only")]
    TMP[("Temp dir<br/>graph.json + manifest")]
    STATE[("Per-user state dir<br/>run file · session logs")]

    REPO -->|parse| ADAPT --> BUILD --> IR --> TMP
    BUILD --> FRESH --> TMP
    P1 -->|"spawns, secrets via env"| P2
    P1 -->|writes run file| STATE

    DEV <-->|"HTTP + UI cookie"| GUARD
    GUARD --> GRAPHRS
    GUARD --> SRC
    GUARD --> ENG
    GUARD --> UI
    TMP --> GRAPHRS
    SRC -->|read| REPO

    ENG <-->|"NDJSON over stdin/stdout"| CE
    ENG <--> AS
    TMP --> CE
    CE -->|read| REPO

    AGENT <-->|"MCP over stdio"| BRIDGE
    BRIDGE -->|reads run file| STATE
    BRIDGE <-->|"HTTP + bearer token"| GUARD
    AS -->|logs calls| STATE
```

### Components

| # | Component | Responsibility | Source |
| --- | --- | --- | --- |
| ① | **CLI** | Argument parsing and orchestration for `analyze`, `start`, `map-error`, `slice`, `serve-agent`, `refresh`, `usage` | [cli/main.py](codemind/cli/main.py), [cli/start.py](codemind/cli/start.py) |
| ① | **Adapter interface** | Four calls every language implements: `detect`, `parse`, `resolve`, `entry_points`, plus optional trace parsing | [adapters/base.py](codemind/adapters/base.py) |
| ① | **Python adapter** | tree-sitter extraction of definitions, scopes, calls and imports; scope-aware resolution with provenance; traceback parser | [adapters/python/](codemind/adapters/python/) |
| ① | **Graph builder** | Drives the adapters in order and merges their nodes and edges. Knows no language | [core/graph/builder.py](codemind/core/graph/builder.py) |
| ① | **IR and validation** | Node and edge model, deterministic serialisation, JSON Schema plus referential checks | [core/ir/](codemind/core/ir/), [schemas/graph.schema.json](codemind/schemas/graph.schema.json) |
| ② | **Workspace server** | Binds `127.0.0.1` only, serves the UI and API, checks credentials, forwards context requests | [server/src/main.rs](codemind/server/src/main.rs), [server/src/api.rs](codemind/server/src/api.rs) |
| ② | **Graph service** | Loads the graph, answers subsets and node details, projects edges onto visible nodes | [server/src/graph.rs](codemind/server/src/graph.rs) |
| ② | **Source access** | Serves only UTF-8 files inside the canonical root; no hidden or ignored paths, symlinks resolved | [server/src/source.rs](codemind/server/src/source.rs) |
| ② | **Engine bridge** | Spawns the worker, one request at a time over newline-delimited JSON; answers 503 if it dies | [server/src/engine.rs](codemind/server/src/engine.rs) |
| ③ | **Context worker** | Entry point of the long-lived Python process; routes each op to the engine or the agent service | [core/context/worker.py](codemind/core/context/worker.py) |
| ③ | **ContextEngine** | Error mapping, slices, on-demand retrieval, per-session coverage and edit readiness | [core/context/](codemind/core/context/) |
| ③ | **AgentService** | Agent sessions, the ten MCP tools, context bundles, freshness, refresh, token measurement | [core/agent/](codemind/core/agent/) |
| ④ | **MCP bridge** | Stateless stdio MCP server; forwards each tool call to the workspace and returns its text unchanged | [agent/serve.py](codemind/agent/serve.py) |
| — | **React workspace** | Map (React Flow + ELK), file tree, source view, Error tab, Agent tab and Call Inspector | [web/frontend/src/](codemind/web/frontend/src/) |

---

## 3. Data flows

### Flow A: analyse and launch (`codemind start`)

> **Talk track:** "Start is a pipeline. Adapters parse, the builder merges, the graph is validated, then the CLI launches the server and waits for it to say where it is listening. If it bound anywhere but localhost, the CLI kills it."

```mermaid
sequenceDiagram
    autonumber
    participant U as Developer
    participant CLI as CLI (start.py)
    participant AD as PythonAdapter
    participant B as build_graph
    participant S as codemind-server
    participant W as Context worker
    participant BR as Browser

    U->>CLI: codemind start path
    CLI->>CLI: find_server_binary (fail fast)
    CLI->>B: build_with_manifest(root, adapters)
    B->>AD: detect(root)
    B->>AD: parse(file), one per file
    B->>AD: resolve(graph, parsed)
    B->>AD: entry_points(graph)
    B-->>CLI: graph + sha256 manifest
    CLI->>CLI: validate_graph, write to temp dir
    CLI->>S: spawn with --graph --root --engine-python, secrets in env
    S->>W: spawn worker, secrets removed from its env
    W-->>S: {"ready": true}
    S-->>CLI: CODEMIND_LISTENING 127.0.0.1:port
    CLI->>CLI: write run file (port, connect token)
    CLI->>BR: open /auth?code=one-time
    BR->>S: GET /auth sets HttpOnly cookie, then GET /api/graph
```

Key code:

- Pipeline order is fixed in [build_graph](codemind/core/graph/builder.py#L19-L47): `detect → parse → resolve → entry_points`.
- [launch_server](codemind/cli/start.py#L91-L132) passes secrets through the environment, never argv, and refuses any bind address other than `127.0.0.1`.
- [Engine::start](codemind/server/src/engine.rs#L61-L90) strips the three secrets from the worker's environment and waits for its ready line.
- The graph is written to `tempfile.mkdtemp`, and the run file goes to the per-user state dir ([runfile.py](codemind/core/agent/runfile.py)), so nothing is written into the project.

### Flow B: developer maps an error (Error tab)

> **Talk track:** "The developer pastes a traceback. The Rust server does not understand Python traces, so it forwards the request to the worker. The worker maps each frame to a function with a certainty level, then builds a budgeted slice. Everything returned points back at a graph node or edge."

```mermaid
sequenceDiagram
    autonumber
    participant BR as Browser (ErrorPanel)
    participant S as Server (api.rs)
    participant E as engine.rs
    participant W as worker.py
    participant CE as ContextEngine

    BR->>S: POST /api/error {text}
    S->>S: guard: Host, Origin, JSON content type
    S->>E: call("error", args)
    E->>W: {"id":7,"op":"error","args":{...}}
    W->>CE: handle("error")
    CE->>CE: adapter.parse_trace, mark external frames
    CE->>CE: frame file + line inside function = direct
    CE->>CE: call path over existing calls edges, gaps reported
    CE-->>W: matches, certainty, unmatched, gaps
    W-->>E: {"id":7,"status":200,"body":{...}}
    E-->>S: 200 + body
    S-->>BR: mapping
    BR->>S: POST /api/slice {mapping, budget}
    S->>W: slice
    W-->>BR: items with ref, reason, via edge, plus cut list
    BR->>BR: draw rings, call path and slice overlay on the map
```

Key code:

- Op dispatch table: [ContextEngine.handle](codemind/core/context/engine.py#L98-L122).
- Certainty rules (`direct`, `symbol`, `candidate`, `selected`): [mapping.py](codemind/core/context/mapping.py).
- Budgeted slice where every item names the edge that brought it in: [slice.py](codemind/core/context/slice.py).
- Traceback parsing as pure text, including chained exceptions and exception groups: [adapters/python/trace.py](codemind/adapters/python/trace.py).
- Map overlays in the UI: [context/overlay.ts](codemind/web/frontend/src/context/overlay.ts), [ui/ErrorPanel.tsx](codemind/web/frontend/src/ui/ErrorPanel.tsx).

### Flow C: AI agent calls a tool

> **Talk track:** "The agent never talks to the worker directly. The MCP bridge finds the workspace through the run file, opens a session with the connect token, and gets a revocable session token. Every call is validated, executed, recorded and returned as the exact same text the developer can inspect."

```mermaid
sequenceDiagram
    autonumber
    participant A as AI agent
    participant BR as serve.py (MCP bridge)
    participant S as Server (api.rs)
    participant AS as AgentService
    participant CE as ContextEngine
    participant UI as Agent tab

    A->>BR: tools/call get_context_bundle {kind, ...}
    BR->>BR: read run file: port + connect token
    BR->>S: POST /api/agent/sessions (bearer connect token)
    S->>AS: agent.open, _actor=connect
    AS-->>BR: session_id + session token
    BR->>S: POST /api/agent/call (bearer session token)
    S->>S: guard rejects any request with an Origin header
    S->>AS: agent.call, _actor=agent
    AS->>AS: check ACTORS table, validate args with JSON Schema
    AS->>CE: tool handler: search, mapping, retrieval, bundle
    AS->>AS: wrap repo text as untrusted, wire.canonical, measure size
    AS->>AS: session.record to memory and state-dir log
    AS-->>S: {is_error, text, structured}
    S-->>BR: same text
    BR-->>A: CallToolResult(text)
    UI->>S: GET /api/ui/agent/sessions/{id} (UI cookie)
    S-->>UI: call history, sizes, exact text, overlay nodes
```

Key code:

- Bridge and run-file lookup: [Bridge.call](codemind/agent/serve.py#L90-L106).
- Three credentials, each with its own scope, and the `_actor` tag the server sets: [api.rs header](codemind/server/src/api.rs#L1-L12), [ACTORS](codemind/core/agent/service.py#L36-L38).
- Validation, execution and recording: [AgentService.op_agent_call](codemind/core/agent/service.py#L107-L152).
- The ten tools and their schemas: [core/agent/tools.py](codemind/core/agent/tools.py).
- Bundles for `error`, `understand_feature`, `locate_implementation`, `assess_impact`: [core/agent/bundle.py](codemind/core/agent/bundle.py).
- Task search is deterministic IDF scoring over names, paths, identifiers and literals, with no LLM: [core/agent/search.py](codemind/core/agent/search.py).
- Exact wire text and the chars ÷ 4 token estimate: [core/agent/wire.py](codemind/core/agent/wire.py).

### Flow D: refresh after files change

> **Talk track:** "Each file's hash is recorded at analysis time, so results can flag stale files. A refresh re-runs the same builder, writes a new graph, and the server swaps it in atomically."

```mermaid
flowchart LR
    T["refresh_graph tool,<br/>Refresh button or<br/>codemind refresh"] --> S["Server<br/>forward_with_reload"]
    S --> W["AgentService.refresh"]
    W --> R["reanalyse:<br/>full build_graph"]
    R --> G[("new graph.json<br/>+ manifest")]
    W -->|"graph_path"| S
    S -->|"reload, bump graph_version"| M["Map reloads"]
```

- Freshness check against the manifest's sha256 values: [freshness.py](codemind/core/agent/freshness.py).
- Full re-analysis, since the builder has no incremental mode: [refresh.py](codemind/core/agent/refresh.py).
- Graph swap in the server: [forward_with_reload](codemind/server/src/api.rs#L416-L430).

---

## 4. Design decisions and trade-offs

> **Talk track:** pick two or three of these, depending on time.

| Decision | Why | Trade-off |
| --- | --- | --- |
| **One language-neutral IR**, adapters at the edge | Server, engine and UI never change when a language is added | Each adapter is still substantial work (parser, resolver, trace format) |
| **Rust server, Python worker** | Rust handles HTTP, security checks and graph aggregation fast; Python keeps tree-sitter adapters and trace parsing in one place | Two runtimes; the worker processes one request at a time behind a mutex |
| **Worker over NDJSON on stdin/stdout** | No extra port, simple protocol, easy to test; worker failure degrades to 503 while the map keeps working | Requests are serialised |
| **Provenance on every edge** | A parser cannot resolve dynamic dispatch or reflection; guessing silently would mislead | The map shows dashed `inferred` edges that users must interpret |
| **Certainty on every error match** | Only a frame with file and line inside a function is `direct`; text search stays `candidate` | Plain error messages give weaker results |
| **Deterministic search, no LLM in the core** | Results are reproducible and explainable; no source leaves the machine | Less semantic matching than embeddings |
| **Slice plus on-demand retrieval** | A small slice is not enough to edit safely; whole files waste context | The agent has to make more calls |
| **Agent sees exactly what the developer can inspect** | The text recorded is the text returned, byte for byte | Responses carry metadata, so they are not the smallest possible |
| **Three scoped credentials** | Connect token opens sessions; session token makes calls and can be revoked; UI cookie unlocks the Inspector | More moving parts in `codemind start` |
| **Localhost only, Host and Origin checks** | Defends against DNS rebinding and browser-originated agent calls | No remote or shared workspace |
| **Same aggregation rule in Rust and TypeScript** | Map edges always stand for real graph edges; a cross-check test keeps them aligned ([graph.rs](codemind/server/src/graph.rs), [projection.ts](codemind/web/frontend/src/graph/projection.ts)) | Logic is duplicated in two languages |

---

## 5. Limits and what comes next

> **Talk track:** "What is built: static analysis, error mapping, slices and the agent layer, for Python. What is not built yet is the runtime half."

| Today | Next |
| --- | --- |
| Python only | Go (gopls, Delve), then Rust and C adapters |
| Full re-analysis on refresh | File watching and incremental graph patches |
| No runtime data; `observed` edges are never emitted | Debug Adapter Protocol runtime overlay, debugpy first |
| Function-level graph | Function workflow view from a control flow graph |
| Agent edits with its own tools | Approved edits and test runs shown as evidence in the workspace |

**Tests:** 242 Python tests (`pytest codemind/tests`), Rust tests (`cargo test`), and frontend tests (`npm test`), including a cross-check that the Rust and TypeScript aggregation agree.

---

## Appendix: where to start reading the code

1. [cli/start.py](codemind/cli/start.py): how everything is launched.
2. [adapters/base.py](codemind/adapters/base.py): the contract every language implements.
3. [core/graph/builder.py](codemind/core/graph/builder.py): 47 lines that build the whole graph.
4. [server/src/api.rs](codemind/server/src/api.rs): routes, credentials and the security guard.
5. [core/context/worker.py](codemind/core/context/worker.py): how requests reach the engine and agent service.
6. [core/agent/service.py](codemind/core/agent/service.py): one agent tool call from start to finish.
