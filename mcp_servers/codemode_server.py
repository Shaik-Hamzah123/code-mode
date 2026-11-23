"""Code Mode: the same tools, hidden behind three meta-tools.

The client only sees `search`, `get_schema` and `execute`. The model discovers tools on demand and
writes one Python script that chains `call_tool(...)` calls inside a sandbox, so only the final
value returns to the model.

    uv run python -m mcp_servers.codemode_server      # stdio

Code Mode lives under `fastmcp.experimental` as of FastMCP 4.2, so its API may change.
"""

from fastmcp import FastMCP
from fastmcp.experimental.transforms.code_mode import CodeMode

from app.backend.settings import get_settings
from mcp_servers.tools import register_tools

mcp = FastMCP("RetailBank", transforms=[CodeMode(max_tool_calls=get_settings().CODEMODE_MAX_TOOL_CALLS)])
register_tools(mcp)

if __name__ == "__main__":
    mcp.run(show_banner=False)  # stdio; keep stdout clean for the MCP protocol
