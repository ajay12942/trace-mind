# CodeMind pre-reading: problem statement and landscape

Dec 20, 2026 · @Ajay kumar T A

## Purpose of this pre-read

The next session decides which problem CodeMind should solve first and how we will validate it. Read this before the session; it takes about 15 minutes.

We already know that developers struggle to understand and debug AI-generated code. We have not yet shown that a visual, runtime-aware map is the right answer. Debuggers, call hierarchies, AI assistants and architecture tools each cover part of the problem. CodeMind’s case rests on what they fail to solve together, not on visualisation being new.

Come prepared to discuss the open questions in the last section, especially which persona we interview first and what evidence would change our direction.

## Problem statement

**Developers, whatever their experience, find it hard to understand and debug AI-generated software once it becomes complex, unfamiliar or spread across many functions and files.**

AI-assisted development lets people describe requirements in natural language and get working applications back. Being able to generate code does not mean being able to understand, verify, debug and maintain it. The gap widens when the code uses an unfamiliar language, framework or architecture.

Existing tools offer navigation, debuggers, call hierarchies and AI explanations. Developers still have to connect these sources in their heads to understand the application’s logic and what actually happens at runtime. The result is a gap between generating software and confidently owning it.

**Core challenges**

1. **Language and framework familiarity.** The developer knows what the feature should do but not the language or framework the AI chose.
2. **Codebase comprehension.** How functions, modules and dependencies interact gets harder to follow as the application grows.
3. **Execution flow visibility.** There is no single view of which functions run, in what order, under which conditions, and how data changes along the way.
4. **Debugging complexity.** Finding a root cause means linking runtime behaviour to code across several files.
5. **Developer confidence.** Without understanding the code, developers keep asking AI to explain and fix changes they cannot verify.

These five are not separate problems. They are stages of one lifecycle: AI generates code, the developer cannot follow it, flow is hard to see, an error crosses several functions, and the developer accepts an AI fix they do not fully understand.

**Opportunity statement.** How might we help developers understand, navigate and debug software through an interactive, language-independent visual representation of its logic and execution, whatever their familiarity with the language?

**Desired outcome.** A developer can see what each function does, how functions interact, how data moves, how execution passes through conditions and branches, and where an error occurs and what it affects. The goal is a second way to understand code alongside the source, not a replacement for it.

## Evidence and validation status

Survey data shows that the problem exists. It does not yet show that our solution is wanted. The figures below are taken from the team’s problem framing; check each one against its original report before quoting it externally.

| Finding | Figure | Base | Source |
| --- | --- | --- | --- |
| Met AI solutions that are almost right, but not quite | 66% | 31,476 responses to the AI frustrations question | Stack Overflow Developer Survey 2025 |
| Find debugging AI-generated code more time-consuming | 45% | Same question, multiple answers allowed | Stack Overflow Developer Survey 2025 |
| Use AI to explain or understand existing code | 80% | Developers with up to 10 years’ experience; 1,149 respondents | Sonar State of Code 2026 |
| Lose productivity debugging legacy or poorly documented code | 30% | 626 frequent AI users | Sonar State of Code 2026 |
| Spend toil correcting or rewriting AI-generated code | 25% | 626 frequent AI users | Sonar State of Code 2026 |
| Struggle to find information or understand existing systems | 21% | 626 frequent AI users | Sonar State of Code 2026 |
| ChatGPT users who use it for codebase understanding | 43% | Users of that tool only | HackerRank 2025 Developer Skills Report |
| ChatGPT users who use it for debugging | 45% | Users of that tool only | HackerRank 2025 Developer Skills Report |

Code understanding is already an established AI-assisted activity. The question is whether we can deliver that understanding better.

| Hypothesis | Status |
| --- | --- |
| AI-generated code is not always reliable | Strong supporting evidence |
| Debugging generated code is difficult | Strong supporting evidence |
| Understanding existing codebases is a challenge | Supporting evidence |
| Combining existing capabilities visually adds value | Partially established; needs competitive testing |
| Developers want a visual representation (and which kind) | Unvalidated |
| A unified visual debugger improves comprehension and debugging | Not tested; needs a prototype study |

## Existing tools and the gap

Every capability CodeMind proposes already exists somewhere. What no tool does is connect source code, application logic, runtime behaviour and debugging insight in one view. We should never claim that nobody has built visual code debugging.

| Category | Examples | What it already solves | What it leaves to the developer |
| --- | --- | --- | --- |
| IDEs and debuggers | VS Code, IntelliJ IDEA | Breakpoints, stepping, variables, call stack | Interpreting raw execution detail into application logic |
| Call hierarchy and navigation | IntelliJ Call Hierarchy, Sourcegraph | Callers, implementations, definitions, references | Why a function is called; the actual execution order |
| AI coding assistants | GitHub Copilot, Cursor | Explaining code and repositories, suggesting fixes, generating code | Rebuilding relationships and flow from a conversational answer |
| Architecture visualisation | Dependency graphs, UML, architecture mappers | Components and their dependencies | Function-level execution and live debugging |

| Capability | Today | Opportunity |
| --- | --- | --- |
| Understand individual functions | Yes | Explanation in context of the whole flow |
| Find function dependencies | Yes | Interactive relationship map |
| Understand execution flow | Partially | End-to-end visual execution |
| Identify runtime errors | Yes | Errors mapped onto visual nodes |
| Understand unfamiliar languages | AI explanations | Language-independent view of logic |
| Trace data between functions | Partially | Visual data-flow tracking |
| Debug through visual interaction | Limited and fragmented | Integrated visual debugging |

The value is not the diagram. It is joining static understanding with real runtime behaviour, so the developer does not have to switch between four tools to answer one question.

## Pain points and personas

The agreed scope covers all three situations (unfamiliar language, large interconnected codebase, hard-to-debug flows) for both beginners and experienced developers. The pain points below are hypotheses to test in interviews, not validated facts.

| # | Pain point | In the developer’s words |
| --- | --- | --- |
| 1 | Language barrier | I understand the functionality, but not the language or framework used to build it. |
| 2 | Code comprehension | I can read each function, but I can’t see how everything connects. |
| 3 | Execution visibility | I don’t know which functions run, in what order, or under what conditions. |
| 4 | Debugging complexity | I get an error, but finding its root cause across files is hard. |
| 5 | AI dependency | I keep asking AI to explain or fix code instead of understanding it myself. |

| Persona | Who they are | Core difficulty | Main pain points |
| --- | --- | --- | --- |
| A. AI-assisted beginner | Generates apps from prompts; may not know the language; relies on AI to explain errors | Understanding the implementation, and whether an AI fix is correct | 1, 5 |
| B. Experienced developer | Knows several languages; uses AI for larger features in unfamiliar frameworks | Understanding the implementation at scale, across many files | 2, 3 |
| C. Developer investigating failures | Knows the intended behaviour; hits unexpected errors | Connecting an error to what actually executed | 3, 4 |

The personas are provisional. We need interviews or observation sessions before treating them as real segments, and we should compare beginner and experienced answers rather than assume the same needs.

## Why a static map is not enough

A flowchart shows what can happen; it cannot show what did happen. That is why CodeMind needs two linked views.

Take an order flow: submit order, validate, check inventory, process payment, confirm. Suppose payment fails only when the inventory service returns one particular response. A static diagram cannot tell you what data passed between the steps, which condition was false, whether a step ran at all, where the exception started, or what it affected downstream.

|  | Static code understanding | Runtime visual debugging |
| --- | --- | --- |
| When | Before execution | During or after execution |
| Shows | Functions and relationships, conditions and branches, inputs, outputs, dependencies, overall workflow | Actual execution path, variable values, data changes, failed conditions, exceptions, root cause and affected functions |
| Answers | What could happen? | What did happen, and why? |
| CodeMind mode | Application map, function workflow | Runtime execution map |

Linking the two views, on the same nodes, is likely CodeMind’s strongest point of difference.

## Where CodeMind stands today

CodeMind is a local tool started with one command, `codemind start`. It turns a repository into a live, interactive map of its structure, logic and execution, which developers and AI agents share. The proof of concept targets Python end to end first, with Go next and then Rust and C.

| Capability | What it does | Pain points it targets |
| --- | --- | --- |
| Understand | Analyses the repository and keeps a live map of files, functions and relationships | 1, 2 |
| Investigate | Maps errors and stack traces to the functions involved, labelled by certainty, and overlays what actually ran | 3, 4 |
| Supply context | Gives an AI agent a focused slice, with full source retrievable on demand | 5 |
| Act | The agent edits the real workspace and runs tests; the developer reviews the evidence | 4, 5 |

The map has three modes: application map (static), function workflow (logic) and runtime execution map (live debugging). Every edge is marked static (confirmed), inferred (heuristic or AI) or observed (seen at runtime), so the map does not overstate what it knows.

**Progress against milestones** (from the repository history)

| Milestone | Scope | Status |
| --- | --- | --- |
| M1 graph core | IR schema, Python adapter, valid graph for the FOSSology MCP repository | Done |
| M2 workspace | `codemind start` serves the map with source navigation | Done |
| M3 context | Error-to-function mapping, initial slice, on-demand retrieval | Done |
| M4 agent loop | Agent tools, workspace edits, test runs, Agent panel | In progress |
| M5 live and debug | File watching, Python runtime overlay with debugpy | Not started |
| M6 second language | Go static analysis, then Delve | Not started |

The POC demo uses the FOSSology MCP repository and a `folder_id=-1` error to show mapping, slicing and agent investigation. It does not need to show a successful fix.

## Technical approach and guardrails

An LLM reading source code and drawing a diagram would look good and be wrong too often. CodeMind builds the map from program analysis and uses the LLM only to explain it.

| Technique | Role in CodeMind | Status in the POC |
| --- | --- | --- |
| Abstract syntax tree (Tree-sitter) | Syntax structure of each language | Python in use |
| Language server (Pyright, gopls, rust-analyzer, clangd) | Resolves what each symbol refers to | Python in use |
| Common intermediate representation | One language-independent graph with provenance on every edge | In use |
| Call graph | Which functions call which | In use |
| Control flow graph | Branches, loops and execution paths inside a function | Planned (function workflow mode) |
| Data flow analysis | How values move between functions | Release 0.2 |
| Runtime instrumentation (Debug Adapter Protocol) | What actually ran, with variables and exceptions | M5, Python first |
| LLM | Turns structures into readable explanations; investigates and proposes fixes | Agent loop, M4 |

**Guardrails from the base documentation**

- Analysis is read-only and never runs repository code; running or debugging needs an explicit developer action.
- Structure, execution and agent context are shown as separate layers, never silently merged.
- Edges a parser cannot confirm (dynamic dispatch, reflection, macros) are marked inferred until a run confirms them.
- The agent must retrieve a full function, its imports and constants before editing it.
- Everything stays on the local machine.

## Discussion, discovery and next steps

We are at the Empathise stage: the problem has desk-research support, and the solution has none yet. The session should agree how we get user evidence.

**Questions for the session**

- [ ] Which persona do we interview first, and how many people per persona?
- [ ] What result from interviews or prototype tests would make us narrow or change the scope?
- [ ] Which representation do we test: mind map, flowchart, interactive graph, or more than one?
- [ ] How do we compare CodeMind against existing tools fairly (same task, same codebase, timed)?
- [ ] Is the FOSSology MCP demo representative of the AI-generated code our personas work with?

**Interview questions** (neutral, so they do not lead toward our solution)

1. When you work with AI-generated code, how do you understand what it actually does?
2. Have you understood a requirement but struggled with the generated implementation? What happened?
3. What do you do when you hit an error in an unfamiliar codebase?
4. How do you understand relationships between functions across several files today?
5. Have you accepted an AI change without fully understanding its impact?
6. What information is hardest to get while debugging?
7. How long do you spend understanding generated or unfamiliar code before changing it?

**Discovery roadmap** (Design Thinking with Agile discovery)

1. **Empathise:** interview developers and observe their workflows. *Current stage.*
2. **Define:** finalise personas, user journeys, root causes and the problem statement.
3. **Ideate:** explore visual representations, interactive debugging and comprehension experiences.
4. **Prototype:** a clickable prototype on a sample application with generated code.
5. **Validate:** compare how developers understand and debug with existing tools versus CodeMind.
6. **Agile delivery:** turn validated needs into epics, features, user stories and acceptance criteria.
