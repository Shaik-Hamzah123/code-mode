"""How an MCP server is launched: a stdio subprocess, one per mode."""

import sys

from fastmcp.client.transports import StdioTransport

from app.backend.config import PROJECT_ROOT, SERVER_MODULES
from app.backend.settings import get_settings


def server_transport(mode: str, extra_tools: int | None = None) -> StdioTransport:
    """Launch the chosen server as a stdio subprocess.

    stdio subprocesses do NOT inherit our environment, so everything the server needs is passed
    explicitly.
    """
    s = get_settings()
    extra = s.EXTRA_TOOLS if extra_tools is None else extra_tools
    return StdioTransport(
        command=sys.executable,
        args=["-m", SERVER_MODULES[mode]],
        env={
            "EXTRA_TOOLS": str(extra),
            "CODEMODE_MAX_TOOL_CALLS": str(s.CODEMODE_MAX_TOOL_CALLS),
            "DATA_DIR": str(s.DATA_DIR),
            "PYTHONPATH": str(PROJECT_ROOT),
            "FASTMCP_LOG_LEVEL": "WARNING",  # silence the per-launch startup banner/INFO logs
        },
        cwd=str(PROJECT_ROOT),
    )
