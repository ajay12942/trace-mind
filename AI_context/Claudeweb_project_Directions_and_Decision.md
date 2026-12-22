# CodeMind: Direction and Key Decisions

## 1. Overview
CodeMind is a code-intelligence layer for AI coding agents. It builds a visual code map and an error/graph lineage of a repository, and converts that lineage into a compact context for the agent.

## 2. Core Intent
- Connect to VS Code agents.
- Convert error and graph lineage into compact context, so the agent reads fewer files and debugs faster.
- First stage is read-only.
- The project is a proof of concept (POC).

## 3. Positioning
CodeMind is a debugging tool for vibe coders. A repository (new or old) hits a bug or error, and the coding agent uses CodeMind's error lineage to find and fix it.

## 4. Phase 4 Decisions

| Area | Decision |
|---|---|
| Role | Read-only MCP intelligence layer; agents keep their native editing and testing |
| Goal | Reduce existing coding agents' token use and repo exploration |
| Focus | Error-first debugging via `get_error_lineage`, reusing the Phase 3 mapping |
| Language support | Python adapter only, with the adapter boundary kept for future languages |
| Evaluation | One real debugging task |

## 5. Deferred
- Task-driven retrieval
- Impact analysis
- Additional language adapters
- Runtime debugging
- File watching