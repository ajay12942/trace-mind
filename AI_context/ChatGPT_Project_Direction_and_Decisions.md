# CodeMind --- Project Direction & Key Decisions

**Decision-history snapshot:** December 18--20, 2026\
**Purpose:** Consolidate the product direction, architectural choices,
scope boundaries, POC priorities, and unresolved questions discussed
during the project.

> **Evidence note:** This document reflects the decisions and
> implementation updates visible in the project conversation history.
> Items marked as unresolved or requiring verification should not be
> treated as completed decisions or validated capabilities.

------------------------------------------------------------------------

## 1. Executive summary

CodeMind evolved from a visual code-understanding tool into an
**agent-agnostic, graph-powered intelligence layer for AI coding
agents**.

The central idea is to analyse a repository, build a structural
representation of its code and relationships, and provide an existing AI
coding agent with relevant, bounded context. This should reduce
unnecessary repository exploration and help agents identify where to
investigate when debugging.

CodeMind is **not intended to become another AI coding agent**. Existing
agents remain responsible for investigating issues, editing code,
running commands, executing tests, and validating fixes.

### Core product statement

> CodeMind is an agent-agnostic, graph-powered code intelligence
> platform that helps AI coding agents understand repository structure,
> trace code relationships and error lineage, and retrieve relevant,
> bounded context through MCP --- reducing unnecessary code exploration
> while leaving debugging, code modifications and execution entirely
> under the control of existing agents.

### The core value proposition

An AI agent should not have to rediscover a repository's structural
relationships from scratch for every task. CodeMind can provide a
relevant representation of those relationships so the agent can spend
more effort investigating and solving the actual problem.

------------------------------------------------------------------------

## 2. Original problem and product vision

The problem motivating the project:

-   AI coding agents spend time reading files to understand an
    unfamiliar repository.
-   They must discover relationships between functions, modules,
    dependencies, and execution paths.
-   Debugging can require substantial exploration before the agent finds
    where an error originates.
-   Some of this exploration could be reduced if repository structure
    and relationships were indexed ahead of time.

The proposed solution is to build a graph-based representation of the
repository and turn relevant graph information into compact,
understandable context that an AI agent can consume.

**Important distinction:** The goal is not merely to reduce token
consumption. It is to reduce unnecessary exploration while preserving
the context needed for accurate debugging.

------------------------------------------------------------------------

## 3. Product boundaries: what CodeMind does and does not do

A major decision made during December 19--20 was to keep CodeMind as a
read-only intelligence and context layer. The existing AI agent retains
responsibility for development work.

### CodeMind responsibilities

-   Understand repository structure.
-   Build and query code graphs.
-   Trace function and dependency relationships.
-   Identify relevant code paths.
-   Analyse error lineage.
-   Retrieve bounded context.
-   Provide structured context through MCP.
-   Expose graph information through a visual interface.

### Existing AI agent responsibilities

-   Read and search source files.
-   Investigate the actual bug.
-   Determine the root cause.
-   Edit existing files.
-   Create or delete files.
-   Execute terminal commands.
-   Run tests.
-   Debug and validate fixes.

### Explicit scope boundaries

  Capability                                       Decision
  ------------------------------------------------ ----------
  CodeMind edits source files                      No
  CodeMind creates or deletes project files        No
  CodeMind executes terminal commands              No
  CodeMind approves or applies code changes        No
  CodeMind retrieves graph context                 Yes
  CodeMind traces code relationships and lineage   Yes
  Existing agents perform debugging                Yes
  Existing agents execute tests                    Yes

This boundary prevents CodeMind from becoming a competing coding agent
or a replacement for Claude Code, Cursor, or VS Code agents.

------------------------------------------------------------------------

## 4. Developer experience: two primary workflows

The product direction retained both a visual repository-understanding
workflow and an agent-assisted debugging workflow.

### Workflow A --- Understand a project

1.  Developer clones or generates a repository.
2.  Developer runs `codemind start`.
3.  CodeMind detects supported languages and indexes the project.
4.  The application opens an interactive application map.
5.  Developer selects a function or graph node.
6.  Developer expands its internal logic and relationships.
7.  Source Explorer navigates from graph nodes to their corresponding
    source locations.

**Purpose:** Understand the architecture and navigate relationships
without manually opening every file.

### Workflow B --- Debug an error

1.  Developer pastes an error message or stack trace, or selects a
    relevant function.
2.  CodeMind identifies relevant graph nodes.
3.  CodeMind traces relationships and potential error lineage.
4.  CodeMind generates a bounded context representation.
5.  An AI agent consumes that context through MCP.
6.  The agent investigates the actual source, determines the cause, and
    performs the fix.

**Key decision:** The graph helps the agent identify where to
investigate. It does not independently declare that a bug has been fixed
or replace the agent's debugging process.

------------------------------------------------------------------------

## 5. Architecture and graph intelligence

The architectural direction is to build a structural representation of a
repository and use it as the foundation for context retrieval.

  -----------------------------------------------------------------------
  Area                                Direction
  ----------------------------------- -----------------------------------
  Repository analysis                 Static code understanding

  Graph representation                Functions and their relationships

  Code navigation                     Graph nodes linked to source
                                      locations

  Debugging                           Error lineage and dependency
                                      tracing

  Context retrieval                   Relevant graph-based context, not
                                      an unrestricted repository dump

  Context delivery                    Structured, bounded context bundle

  Agent communication                 MCP

  Code execution                      Existing agent's responsibility
  -----------------------------------------------------------------------

### Context-bundle decision

CodeMind should not expose the entire graph to an AI agent by default.
Instead, it should provide a `get_context_bundle` mechanism that
retrieves context relevant to a task.

Intended flow:

1.  Receive a developer task, error, stack trace, or selected code
    location.
2.  Search the graph and trace relevant relationships.
3.  Identify relevant nodes and dependencies.
4.  Generate a bounded, structured context bundle.
5.  Deliver the bundle through MCP.
6.  Let the existing agent investigate and debug.

The Phase 4 implementation was described as supporting four
context-bundle modes. The key design principle was to provide different
bounded retrieval experiences rather than one unrestricted repository
dump.

------------------------------------------------------------------------

## 6. Visual application map and source navigation

The visual interface remains an important part of the product.

Its purpose is to let developers inspect the repository's structure and
understand how code elements relate to one another.

The intended experience includes:

-   An interactive application map.
-   Selectable function and code nodes.
-   Expandable internal logic and relationships.
-   Navigation from graph nodes to source code.
-   A Source Explorer connected to source locations.

The visual map is one interface to CodeMind's underlying repository
intelligence. It is not the entire product.

------------------------------------------------------------------------

## 7. Multilingual and polyglot repository support

On December 19, the project discussion explicitly raised repositories
containing interconnected technologies, for example:

-   TypeScript frontend.
-   HTML templates.
-   Python FastAPI backend.
-   Cross-language calls and references.

The requirement was not to assume every repository is written in one
language.

However, the POC deadline required a deliberate scope compromise.

  Capability                                POC direction
  ----------------------------------------- --------------------------------------
  Python analysis                           Supported
  TypeScript production adapter             Not included in the agreed POC scope
  HTML production adapter                   Not included in the agreed POC scope
  Polyglot fixture                          Included for testing
  Generic multilingual adapter              Test-only
  Explicit unsupported-language reporting   Required
  Claim of complete multilingual support    Not allowed

**Decision:** Validate that the architecture can accommodate polyglot
repositories without spending the remaining POC time implementing every
language parser.

This is an architectural validation, not proof of production-ready
multilingual analysis.

------------------------------------------------------------------------

## 8. Agent integration: MCP and provider independence

The project moved towards an agent-agnostic MCP architecture.

Intended compatibility includes:

-   Claude Code.
-   Cursor.
-   VS Code AI agents.
-   Other MCP-compatible coding agents.

The decision was not to tightly couple CodeMind to a single AI provider
or coding agent.

### Phase 4 MCP direction

The accepted implementation direction included:

-   MCP server.
-   Ten approved MCP tools.
-   Bounded context retrieval.
-   `get_context_bundle`.
-   Task-oriented search.
-   Freshness detection and refresh.
-   Agent session handling.
-   Agent Inspector.
-   Structured context delivery.
-   Agent-agnostic integration.

The command discussed for serving the tools was:

``` bash
codemind serve-agent --root <project>
```

The server exposes the approved tools over stdio and requires
`codemind start` to be running for that project.

An operational decision was that `codemind start` is required; a
separate offline-read mode was outside the agreed scope.

------------------------------------------------------------------------

## 9. Privacy and external AI execution

Source-code privacy was an explicit consideration.

The decisions and constraints were:

1.  CodeMind's local analysis and context retrieval should not require
    sending source code to an external AI provider.
2.  The actual coding agent is a separate system.
3.  Running a real agent may send source code to Anthropic or another
    provider, depending on the agent and its configuration.
4.  Real-agent evaluation therefore requires explicit consent.
5.  The POC should not silently execute an external agent or transmit
    project source.

This is why the Phase 4 implementation was not considered real-agent
validation: no real external AI agent was used.

------------------------------------------------------------------------

## 10. Token usage and performance measurement

The project discussions questioned whether provider-specific token
imports and usage UI would be reliable or consistently accessible.

The resulting measurement direction was:

-   Retain CodeMind's own context and retrieval-size accounting.
-   Do not describe CodeMind's context-size figures as actual provider
    token consumption.
-   Keep external agent usage measurement separate.
-   Evaluate actual token savings only when reliable external
    measurements are available.

### Metrics that must remain distinct

  Measurement             What it demonstrates
  ----------------------- -------------------------------------------
  CodeMind context size   Size of the context retrieved by CodeMind
  Agent input tokens      Actual tokens consumed by the agent
  Files read              Amount of repository exploration
  Debugging accuracy      Whether the correct issue was identified
  Time to resolution      Whether debugging became faster

A reduction in retrieved context is not, by itself, proof of an
equivalent reduction in total agent tokens.

------------------------------------------------------------------------

## 11. POC priorities and deliberate trade-offs

On December 19, the project reached an important delivery decision: stop
extending experiments and build a complete, working end-to-end POC.

The reasoning was that there was already enough preliminary evidence to
justify demonstrating the concept. Further experiments to prove every
performance claim would consume time needed to deliver the product.

### POC priorities

1.  Repository indexing.
2.  Graph construction and visualization.
3.  Source Explorer.
4.  Graph-based search and lineage.
5.  Context-bundle generation.
6.  MCP integration.
7.  AI-agent context consumption.
8.  Demonstrable debugging workflow.

### Deferred or excluded work

  -----------------------------------------------------------------------
  Item                                Decision
  ----------------------------------- -----------------------------------
  Full multilingual production        Deferred
  adapters                            

  Real-agent benchmarking             Deferred

  Provider-specific token integration Questioned; verify final
                                      implementation

  Extensive performance experiments   Deferred

  Source modification by CodeMind     Excluded

  Further architecture redesign       Stop and finish the POC

  Full production readiness           Not claimed
  -----------------------------------------------------------------------

The priority became a working demonstration, not an exhaustive research
result.

------------------------------------------------------------------------

## 12. Phase 4 implementation direction

The Phase 4 architecture discussed the following backend areas:

  -----------------------------------------------------------------------
  Component                           Responsibility
  ----------------------------------- -----------------------------------
  `session.py`                        Agent sessions, tokens, logs, and
                                      JSONL persistence

  `tools.py`                          Ten MCP tool definitions, schemas,
                                      wrappers, and error messages

  `bundle.py`                         Context-bundle generation

  `search.py`                         Task-oriented search and scoring

  Freshness handling                  Detect stale graph information

  Refresh handling                    Refresh graph information

  Agent Inspector                     Inspect agent integration and
                                      session activity

  Evaluation                          Validate context retrieval and
                                      workflow
  -----------------------------------------------------------------------

A milestone was also expected to validate the frontend graph
transformation against the Rust aggregation, rather than assuming that
the two implementations would produce consistent results.

Backend test success alone was not considered proof that the complete
product worked. The frontend and end-to-end experience also needed
validation.

------------------------------------------------------------------------

## 13. Implementation status reported on December 20

The implementation update shared in the conversation reported:

-   Phase 4 was built.
-   Backend and MCP implementation existed.
-   Ten approved MCP tools were exposed.
-   Four context-bundle modes were implemented.
-   Freshness and refresh functionality existed.
-   Agent Inspector was included.
-   Scripted tests were available.
-   Evaluation material was placed under `eval/phase4`.
-   Work remained uncommitted on branch `POC`.

### Important validation limitation

No real AI agent was used.

Therefore, the implementation demonstrated the integration architecture
and scripted behaviour, but did **not** prove improvements in a real
agent's debugging performance.

Do not describe the following as already demonstrated:

-   Actual reduction in agent token consumption.
-   Faster real-agent debugging.
-   Improved real-world root-cause accuracy.
-   Production-ready cross-language analysis.

These require further evaluation.

------------------------------------------------------------------------

## 14. Unresolved questions and verification items

These should remain separate from confirmed product decisions.

  -----------------------------------------------------------------------
  Item                                Status
  ----------------------------------- -----------------------------------
  Remove provider-specific usage      Recommended; final implementation
  import and UI                       needs verification

  Verify session logging does not     Needs verification
  persist complete source code        

  Resolve intermittent                Outstanding
  `ConnectionAborted`                 

  Investigate `argv=5` baseline       Outstanding
  failure                             

  Real-agent debugging evaluation     Not yet performed

  Actual token reduction              Not yet demonstrated

  Production TypeScript and HTML      Future work
  adapters                            

  Cross-language relationship         Not fully validated
  accuracy                            

  Frontend and backend graph          Needs validation
  consistency                         
  -----------------------------------------------------------------------

The cross-language and frontend/backend consistency questions are
particularly important before making claims about complete polyglot
support.

------------------------------------------------------------------------

## 15. Chronological decision history

### December 18 --- Visual code understanding

-   Establish the application-map experience.
-   Connect graph nodes to source navigation.
-   Define the repository-understanding workflow.

### December 19 --- Agent-assisted debugging

-   Refine the purpose around error lineage.
-   Focus on graph relationships and reducing unnecessary agent file
    exploration.
-   Move towards structured, bounded context instead of exposing the
    full repository.
-   Consider interconnected TypeScript, HTML, and Python repositories.
-   Limit actual language implementation for the POC.
-   Prioritise a working end-to-end product over further experiments.

### December 20 --- Agent-agnostic intelligence layer

-   Separate CodeMind's read-only responsibilities from existing agents'
    development responsibilities.
-   Adopt MCP as the integration mechanism.
-   Accept the Phase 4 direction: context bundles, freshness, search,
    sessions, and agent integration.
-   Keep real-agent execution outside the unapproved POC workflow.
-   Freeze product redesign and focus on completing the demonstration.

------------------------------------------------------------------------

## 16. Consolidated product architecture

The product can be understood as three connected layers.

### Layer 1 --- Repository intelligence

-   Static analysis.
-   Function and dependency graph.
-   Code relationships.
-   Source navigation.

### Layer 2 --- Context intelligence

-   Task-based search.
-   Error lineage.
-   Relevant code paths.
-   Bounded context bundles.
-   Freshness management.

### Layer 3 --- Agent integration

-   MCP server.
-   Agent-agnostic tools.
-   Session handling.
-   Context delivery.

### External consumers

-   Claude Code.
-   Cursor.
-   VS Code agents.
-   Other MCP-compatible coding agents.

The external agents retain control of investigation, editing, execution,
and testing.

------------------------------------------------------------------------

## 17. Product direction to preserve

CodeMind is not intended to be:

-   Another source-code visualization application.
-   Another repository search engine.
-   Another AI coding assistant.
-   An autonomous debugging agent.
-   A replacement for an IDE.

It is a **repository intelligence layer that makes existing AI coding
agents more context-aware**.

The visual map is one interface to that intelligence. MCP is the
integration mechanism. Graph-based context retrieval is the core
capability.

### Future feature decision filter

Evaluate future features against this question:

> Does this improve the quality or efficiency of code intelligence and
> context delivery to existing agents, without turning CodeMind into the
> agent itself?

If a feature does not strengthen that purpose, it should not
automatically become part of the product roadmap.

------------------------------------------------------------------------

## 18. Final decision summary

  -----------------------------------------------------------------------
  Dimension                           Direction
  ----------------------------------- -----------------------------------
  Product identity                    Graph-powered code intelligence

  Primary users                       Developers using AI coding agents

  Core problem                        Unnecessary repository exploration
                                      and difficult code-path discovery

  Core technology                     Repository graph and relationship
                                      analysis

  Debugging capability                Error lineage and relevant
                                      code-path discovery

  Context strategy                    Bounded, task-relevant context
                                      bundles

  Integration                         Agent-agnostic MCP

  Visual experience                   Interactive application map and
                                      Source Explorer

  CodeMind permissions                Read-only

  Code modification                   Existing agent

  Execution and testing               Existing agent

  Privacy                             Local CodeMind analysis; explicit
                                      consent for external-agent
                                      evaluation

  POC strategy                        Complete end-to-end demonstration
                                      first

  Performance claims                  Require real-agent measurements

  Multilingual claims                 Limited to implemented and
                                      validated language support
  -----------------------------------------------------------------------

------------------------------------------------------------------------

**Bottom line:** CodeMind's purpose is to make existing AI coding agents
better informed about a repository before and during a debugging task.
It precomputes and exposes useful structural knowledge, traces
relationships and error lineage, and delivers relevant context through
MCP. The agent remains the developer's execution and problem-solving
tool.
