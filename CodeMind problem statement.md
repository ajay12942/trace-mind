# CodeMind: problem statement

## What problem did we choose?

**Developers and AI coding agents cannot easily see which parts of a codebase matter for a given task or bug, so they struggle to understand, debug and safely change code they did not write.**

AI assistants now generate whole features in seconds, often in languages and frameworks the developer does not know well. Generating code is not the same as understanding it. When something breaks, the developer has to work out how the generated functions connect, which of them actually ran, and where the error started. Usually they end up asking the AI to explain or fix code they cannot verify themselves.

AI agents have the mirror-image problem. They are given either too little context, which leads to unsafe edits, or whole files and repositories, which wastes tokens and attention. Nobody can easily see what context the agent actually used.

Survey data shows the problem is real:

- In the 2025 Stack Overflow Developer Survey, 66% of respondents reported AI solutions that are "almost right, but not quite". 45% said debugging AI-generated code takes more time.
- In Sonar's 2026 State of Code survey, 80% of developers with up to 10 years' experience use AI to explain or understand existing code.

The problem shows up in five ways, which we treat as hypotheses to validate with users:

| # | Pain point | In the developer's words |
| --- | --- | --- |
| 1 | Language barrier | I know what it should do, but not the language it was written in. |
| 2 | Code comprehension | I can read each function, but not how they all connect. |
| 3 | Execution visibility | I don't know which functions run, in what order, or why. |
| 4 | Debugging complexity | I have an error, but finding its root cause across files is hard. |
| 5 | AI dependency | I keep asking AI to explain or fix code instead of understanding it. |

These are not five separate problems. They are stages of one: AI generates code, the developer cannot follow it, the flow is hidden, an error crosses several functions, and the developer accepts a fix they do not fully understand.

**Our response is CodeMind.** It turns a repository into a live map of its files, functions and relationships. It maps an error to the functions it came from, saying how sure it is about each match. It gives an AI agent a small, focused slice of code instead of whole files, and shows the developer exactly what the agent received.

## Why is it hard?

### 1. Existing tools already solve parts of it

Debuggers show variables and call stacks. Call hierarchies show who calls whom. Copilot and Cursor explain code. Architecture tools draw dependency graphs. A new tool cannot win by repeating any one of these. The value has to come from connecting them: source code, application logic, runtime behaviour and debugging insight in one place. That is harder to build, and harder to prove useful.

### 2. Reading code is not enough to know what it does

A parser can see that one function calls another by name. It cannot always tell which function that is when the code uses dynamic dispatch, reflection, lookup tables or macros. A map that guesses silently would look convincing but mislead. CodeMind labels every relationship as confirmed (`static`), guessed (`inferred`, with a reason) or seen at runtime (`observed`), and never presents a guess as fact.

### 3. What could happen is not what did happen

A static map shows possible paths. A bug often depends on one particular input taking one particular branch. To explain it you need runtime data: which functions ran, with which values, and where the exception started. Collecting it means running the program under a debugger, which differs for each language. It also raises a safety issue, because analysis must never execute untrusted code without the developer's explicit say.

### 4. Language independence multiplies the work

Every language has its own syntax, symbol rules and debugger. Supporting four languages at the parser level is very different from four complete runtime integrations. CodeMind converts every language into one common graph format, so the core never depends on a language. Each new language is still a substantial adapter to write and test.

### 5. The right amount of context is a moving target

Our early slicing experiment showed that a three-function slice is not enough to edit a file safely. A whole repository, though, defeats the point. CodeMind gives the agent a small starting slice, lets it fetch more on demand, and checks that it has seen the whole function, its imports and its constants before an edit. Getting that balance right varies from one bug to the next.

### 6. Big graphs become unreadable

A real repository has thousands of functions. Showing them all at once produces a picture nobody can use. The map has to start at the application level and let the developer drill down, filter, and layer errors, slices and agent context on top, without hiding which layer is which.

### 7. Benefit is hard to measure

It is easy to show that developers struggle; the surveys do that. It is much harder to show that a visual, runtime-aware map helps them more than the tools they already use. Our evaluation repository has about 1,000 lines, small enough for an agent to read in full, so any token saving there will be small or none. Proving the value needs larger codebases, repeated runs and user studies comparing CodeMind with existing tools on the same tasks.

## What is validated so far

| Claim | Status |
| --- | --- |
| AI-generated code is often not quite right | Supported by survey evidence |
| Debugging generated code is difficult | Supported by survey evidence |
| Understanding existing codebases is a challenge | Supported by survey evidence |
| Developers want a visual, runtime-aware representation | Not yet validated |
| CodeMind improves comprehension or debugging | Not yet tested |

Next we will interview developers, both beginners and experienced, and test a prototype against existing tools.

*Sources: [CodeMind project base documentation](reports/CodeMind%20project%20base%20documentation.md), [CodeMind pre-reading: problem statement and landscape](reports/CodeMind%20pre-reading%20problem%20statement%20and%20landscape.md). Survey figures are as cited there and should be checked against the original reports before external use.*
