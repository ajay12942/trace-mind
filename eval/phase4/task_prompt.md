# Task prompt given to the agent (identical in conditions A and B)

Everything below the line is sent verbatim. It does not mention CodeMind, the hidden
test, or any tool preference: in condition B the agent discovers CodeMind's tools
through MCP and decides on its own whether to use them.

---
In this repository (a FOSSology MCP server), the tools `list_uploads`, `list_jobs` and `get_job_status` accept IDs without validating them. Add ID validation to these three tools, following the existing validator conventions used by the other tools in this codebase. Optional IDs that are not given must keep working. Do not change the behaviour of the other tools. When you are done, briefly summarise what you changed.
