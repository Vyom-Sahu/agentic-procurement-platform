# Agentic procurement platform

## Dependencies

All versions are locked in `uv.lock`. One combination needs an explicit pin:

- `langchain-mcp-adapters` does not work with version 2 of the `mcp` SDK, so `mcp` is held below 2.
  FastMCP 4 requires `mcp` 2, so the lock resolves to FastMCP 3. Lift the pin when the adapters
  support `mcp` 2.
