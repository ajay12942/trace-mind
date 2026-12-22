# MCP servers, external tools and integrations used in development

## MCP servers

One MCP server was configured and used: **CodeMind**, built as part of this project.

- **Purpose:** gives the coding agent (Claude Code) read-only context about the codebase from its call graph, such as functions, callers, callees and error-to-function mapping.
- **Run as:** `codemind serve-agent --root <project>`, over stdio.
- **Configured in:** `.vscode/mcp.json`

```json
{
  "servers": {
    "codemind": {
      "type": "stdio",
      "command": "${workspaceFolder}\\.venv\\Scripts\\codemind.exe",
      "args": ["serve-agent", "--root", "${workspaceFolder}\\fossology_mcp"]
    }
  }
}
```

## External tools

None.

## Integrations

None.
