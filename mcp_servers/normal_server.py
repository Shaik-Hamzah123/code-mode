"""Normal MCP: every tool's name, description and schema is advertised to the client up front.

uv run python -m mcp_servers.normal_server        # stdio
"""

from fastmcp import FastMCP

from mcp_servers.tools import register_tools

mcp = FastMCP("RetailBank")
register_tools(mcp)

if __name__ == "__main__":
    mcp.run(show_banner=False)  # stdio; keep stdout clean for the MCP protocol
