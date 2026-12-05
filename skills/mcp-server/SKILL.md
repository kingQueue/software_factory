---
name: mcp-server
description: Model Context Protocol servers with the official Python FastMCP or TypeScript SDK and stdio transport
playbooks: mcp-python, mcp-typescript
roles: implementer, qa, architect, reviewer
---
- Python: `from mcp.server.fastmcp import FastMCP`; `mcp = FastMCP("name")`; tools via `@mcp.tool()` on typed functions with docstrings; `mcp.run()` (stdio) under `if __name__ == "__main__"`.
- TypeScript: v1 SDK, `McpServer` + `StdioServerTransport`, zod input schemas, NodeNext modules, compiled to dist/server.js.
- Validate inputs, reject path traversal outside an allowed root, never shell out with user input, no secrets in code. Raise errors for invalid input so the client sees isError.
- QA writes tests/sN/cases.json: {"tool_name": {"valid": {...}, "invalid": {...}}} for each tool the slice adds.
- README: install, run, and a client config snippet.
