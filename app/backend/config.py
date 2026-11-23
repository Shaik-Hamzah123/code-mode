"""Static project configuration: paths, constants, and .env loading.

Anything the user is expected to tune lives in settings.py (backed by .env); this file holds
things that are fixed by the project's layout.
"""

from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # app/backend/config.py -> project root
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
RESULTS_DIR = PROJECT_ROOT / "results"
FRONTEND_DIR = PROJECT_ROOT / "app" / "frontend"

# Provider SDKs (anthropic, openai, ...) read their API keys from os.environ, not from our
# Settings object, so export everything in .env into the process environment once, here.
load_dotenv(PROJECT_ROOT / ".env")

MODES = ("normal", "codemode")

# Each mode is a separate MCP server module, launched as a stdio subprocess.
SERVER_MODULES = {
    "normal": "mcp_servers.normal_server",
    "codemode": "mcp_servers.codemode_server",
}

# Catalog sizes used by the `static` command (number of extra padding tools).
EXTRA_TOOL_SCALES = (0, 50, 200)
