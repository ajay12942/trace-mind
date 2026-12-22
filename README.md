# CodeMind

CodeMind turns a code repository into an interactive map in your browser, so you can see how files and functions connect before you change anything. Paste an error and it shows which functions the error came from. Connect an AI coding agent and CodeMind gives it only the code it needs, while you see everything it was given.

It runs locally and never executes the code it analyses.

> **Status:** proof of concept. Only Python projects are analysed today.

![CodeMind application map of a real MCP server project](codemind/docs/screenshots/step2/foss-expanded.png)

## Screenshots

**Explore the code.** Click a function to open its source, with its callers and callees. Solid edges are confirmed from the code; dashed orange edges are inferred, and each one says why.

![Source explorer with callers and callees](codemind/docs/screenshots/step3/sample-function.png)

**Map an error.** Paste a traceback, and every frame is matched to a function with a certainty badge. The call path is drawn on the map, and a small code slice is built around it.

![Error tab mapping a traceback onto the map](codemind/docs/screenshots/phase3/sample-slice-overlay.png)

**See what an AI agent was given.** The Agent tab logs every tool call, its size, and the exact text the agent received. The functions it saw are highlighted on the map.

![Agent tab and Context Inspector](codemind/docs/screenshots/phase4/agent-5-inspector.png)

More screenshots are in [codemind/docs/screenshots/](codemind/docs/screenshots/).

## Architecture

```mermaid
flowchart LR
    DEV["Developer<br/>browser"]
    AGENT["AI agent<br/>Claude Code or any MCP client"]
    REPO[("Your project<br/>read only")]

    subgraph CLI["CLI · Python"]
        ADAPT["Language adapter<br/>tree-sitter"] --> BUILD["Graph builder"] --> GRAPH[("graph.json")]
    end

    subgraph SERVER["Workspace server · Rust · 127.0.0.1"]
        API["API + security checks"]
        UI["React map"]
    end

    subgraph WORKER["Context worker · Python"]
        CE["Error mapping<br/>slices · retrieval"]
        AS["Agent tools<br/>bundles · sessions"]
    end

    BRIDGE["MCP bridge<br/>codemind serve-agent"]

    REPO -->|parse| ADAPT
    GRAPH --> API
    GRAPH --> CE
    DEV <-->|HTTP| API
    API --> UI
    API <-->|"JSON over stdin/stdout"| CE
    API <--> AS
    AGENT <-->|"MCP over stdio"| BRIDGE
    BRIDGE <-->|"HTTP + token"| API
```

1. **CLI** parses the project with tree-sitter (it never imports or runs it) and builds one language-neutral graph of files, functions, calls and imports.
2. **Workspace server** (Rust) serves the map and API on localhost only, and checks every request.
3. **Context worker** (Python) handles error mapping, code slices and the agent tools.
4. **MCP bridge** connects an AI agent to the same server, so every call it makes is logged in the Agent tab.

The full design, with data flows and trade-offs, is in [CodeMind system design.md](CodeMind%20system%20design.md).

## Prerequisites

- [Python 3.11+](https://www.python.org/downloads/)
- [Rust](https://rustup.rs/) (builds the local web server)
- [Git](https://git-scm.com/)

## Quickstart

```bash
git clone https://github.com/ajay12942/trace-mind.git
cd trace-mind

python -m venv .venv
source .venv/bin/activate          # Windows (Git Bash): source .venv/Scripts/activate
pip install -e ".[dev]"

cargo build --release --manifest-path codemind/server/Cargo.toml
```

Try it on the included sample project:

```bash
codemind start codemind/examples/sample_app
```

Your browser opens the map. Click any function to see its code.

## Set up in VS Code

1. Install [VS Code](https://code.visualstudio.com/) and these extensions:
    - [Python](https://marketplace.visualstudio.com/items?itemName=ms-python.python) (required)
    - [rust-analyzer](https://marketplace.visualstudio.com/items?itemName=rust-lang.rust-analyzer) (only if you work on the server)
2. Open the cloned folder: **File > Open Folder** and select `trace-mind`.
3. Open a terminal with **Terminal > New Terminal** and run the [Quickstart](#quickstart) commands from `python -m venv .venv` onwards.
4. Select the virtual environment: press `Ctrl+Shift+P` (`Cmd+Shift+P` on macOS), run **Python: Select Interpreter** and choose `.venv`. New terminals now activate it automatically.
5. Run the tests from the **Testing** panel (flask icon in the sidebar). If asked, choose **pytest** and the root folder; the test path is already set in `pyproject.toml`.
6. Start the map from the terminal:

    ```bash
    codemind start codemind/examples/sample_app
    ```

**Use CodeMind with an AI agent in VS Code** (GitHub Copilot agent mode). Create `.vscode/mcp.json` in the project you want to analyse:

```json
{
  "servers": {
    "codemind": {
      "type": "stdio",
      "command": "codemind",
      "args": ["serve-agent", "--root", "${workspaceFolder}"]
    }
  }
}
```

If VS Code cannot find `codemind`, set `command` to the full path inside your virtual environment, for example `${workspaceFolder}/.venv/Scripts/codemind.exe` on Windows or `${workspaceFolder}/.venv/bin/codemind` on macOS and Linux. Keep `codemind start` running while the agent works.

## Usage

**Open the map** for your own project:

```bash
codemind start path/to/your/project
```

**Find where an error comes from.** Open the **Error** tab and paste a Python traceback, or use the command line:

```bash
codemind map-error traceback.txt --root path/to/your/project
```

**Export the graph** as JSON:

```bash
codemind analyze path/to/your/project -o graph.json
```

**Connect an AI agent** (Claude Code shown). Keep `codemind start` running, then from your project folder:

```bash
claude mcp add codemind -- codemind serve-agent --root .
```

Every call the agent makes appears in the **Agent** tab.

Run `codemind --help` for all commands. The full reference is in [codemind/README.md](codemind/README.md).

## Project structure

```text
codemind/
  cli/           Command-line entry point
  adapters/      Language support (Python today)
  core/          Graph, error mapping and agent context
  server/        Local web server (Rust)
  web/           Browser map (React)
  examples/      Sample projects to try
  tests/         Test suite
eval/            Agent evaluation harness
reports/         Project documentation
context_0/       Archived prototype and old outputs (not used by CodeMind)
```

## Running tests

```bash
pytest codemind/tests
```

## Known limitations

- Only Python is analysed. Go, Rust and C are planned.
- The map does not update by itself when files change; restart or run `codemind refresh`.
- Runtime debugging (seeing what actually ran) is not built yet.

## Contributing

Open an issue to report a bug or suggest an idea. For changes, create a branch, make sure `pytest codemind/tests` passes, and open a pull request.

## License

No license has been chosen yet, so all rights are reserved by default. Ask the maintainer before reusing the code.
