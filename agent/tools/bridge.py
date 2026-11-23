"""The MCP -> LangChain bridge: expose each MCP tool as a LangChain tool and shape what the model sees on failure.

We bridge FastMCP tools into LangChain ourselves rather than depending on langchain-mcp-adapters, which pins an
older `mcp` than the one FastMCP 4.x installs.
"""

import logging
import re
from typing import Any

from fastmcp import Client
from fastmcp.exceptions import ToolError
from langchain_core.tools import StructuredTool, ToolException

log = logging.getLogger(__name__)


_NAMESPACES = ("functions.",)  # prefixes some models put on tool names (OpenAI-style namespacing)
_PREFIXED_CALL = re.compile(r"""(call_tool\(\s*['"])(?:functions\.)""")


def normalize_args(tool_name: str, kwargs: dict) -> dict:
    """Strip a `functions.` namespace the model put on Code Mode tool names.

    `get_schema(tools=["functions.x"])` does not fail, it just answers "Tools not found", and models then loop on
    it (we saw 30 LLM calls). `execute` scripts with `call_tool('functions.x')` fail, costing a retry. Both are
    harness-level normalisation of the model's request, not a change to the tools.
    """
    kwargs = dict(kwargs)
    if tool_name == "get_schema" and isinstance(kwargs.get("tools"), list):
        kwargs["tools"] = [n.removeprefix(_NAMESPACES[0]) if isinstance(n, str) else n for n in kwargs["tools"]]
    if tool_name == "execute" and isinstance(kwargs.get("code"), str):
        kwargs["code"] = _PREFIXED_CALL.sub(r"\1", kwargs["code"])
    return kwargs


def with_hints(msg: str) -> str:
    """Append a one-line fix for mistakes models make in the Code Mode sandbox (only ever on a failure)."""
    hints = []
    if "Unknown tool: " in msg:
        name = msg.split("Unknown tool: ")[-1].split()[0].rstrip(".,)")
        if name.startswith("multi_tool_use"):
            # OpenAI's parallel-call wrapper does not exist in the sandbox.
            hints.append("there is no parallel-call helper; call the real tools one after another with `await`")
        elif "." in name:
            # Some models (gpt-5-mini) namespace names like `functions.list_overdue_loans`.
            hints.append("call_tool takes the bare tool name, without any 'functions.' or other prefix")
        else:
            hints.append("only call tools that `search` returned, using their exact names")
    if "Tool call limit exceeded" in msg:
        hints.append(
            "you exceeded the call budget of one execute(): process the work in batches that fit the budget stated in"
            " your instructions, return each batch's partial result, and combine them yourself"
        )
    if msg.startswith("Tools not found"):
        hints.append("use the exact tool names returned by search, with no prefix such as 'functions.'")
    if "'coroutine' object" in msg:
        hints.append("call_tool is async: write `result = await call_tool(name, params)`")
    if "ImportError" in msg:
        hints.append("the sandbox has no imports; only `await call_tool(name, params)` and plain Python work")
    return f"{msg} ({'; '.join(hints)})" if hints else msg


def to_langchain_tools(client: Client, mcp_tools: list) -> list[StructuredTool]:
    """Wrap each MCP tool as a LangChain tool that forwards calls to the FastMCP client."""

    def make(tool) -> StructuredTool:
        async def call(**kwargs: Any) -> str:
            try:
                res = await client.call_tool(tool.name, normalize_args(tool.name, kwargs))
            except ToolError as exc:
                log.debug("tool %s failed for args %.300r: %s", tool.name, kwargs, exc)
                # e.g. a Code Mode script that raised in the sandbox. Hand the error back to the model so it
                # can fix its script and retry, instead of aborting the whole agent run.
                msg = with_hints(str(exc))
                raise ToolException(msg) from exc
            text = "\n".join(b.text for b in res.content if hasattr(b, "text"))
            # An empty list comes back as zero content blocks: never hand the model an empty string.
            return with_hints(text) if text.startswith("Tools not found") else text or "[]"

        return StructuredTool(
            name=tool.name,
            description=tool.description or "",
            args_schema=tool.input_schema,  # raw JSON schema straight from MCP
            coroutine=call,
            handle_tool_error=True,  # a ToolException becomes the tool result the model reads
        )

    return [make(t) for t in mcp_tools]
