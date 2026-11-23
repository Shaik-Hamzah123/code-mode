"""Run a LangChain agent against either MCP server and track token usage.

    normal   -> the agent is handed every bank tool
    codemode -> the agent is handed search / get_schema / execute

Where the pieces live:
    agent/tools/mcp/transport.py  launch an MCP server as a stdio subprocess
    agent/tools/bridge.py     MCP tools -> LangChain tools, plus fixes for common model mistakes
    agent/agent.py       build_model + build_agent (the create_agent call: model, tools, prompt, middleware)
    agent/middleware.py  parallel-tool-call cap and retries
    agent/logs.py        progress logging       agent/usage.py   token accounting
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from fastmcp import Client
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import StructuredTool

from agent.agent import build_agent, build_model
from agent.logs import StepLogger, short
from agent.prompts import TASK
from agent.tools.bridge import to_langchain_tools
from agent.tools.mcp.transport import server_transport
from agent.usage import UsageTracker, count_tokens
from app.backend.config import SERVER_MODULES
from app.backend.settings import get_settings


async def tool_footprint(mode: str, extra_tools: int = 0) -> tuple[int, int]:
    """(tools advertised, tokens their definitions take up) before the model reads a single word."""
    async with Client(server_transport(mode, extra_tools)) as client:
        tools = await client.list_tools()
    defs = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]
    return len(defs), count_tokens(json.dumps(defs))


# ------------------------------------------------------------------ the agent
@dataclass
class RunResult:
    mode: str
    tools_exposed: list[str]
    answer: str
    usage: UsageTracker
    elapsed_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "tools_exposed": self.tools_exposed,
            "answer": self.answer,
            "elapsed_s": round(self.elapsed_s, 1),
            **self.usage.to_dict(),
        }


def _answer_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


class AgentSession:
    """A long-lived connection to one MCP server, reused across many agent invocations.

    Launching a stdio server costs a second or two, so the web app opens one session per mode at
    startup and reuses it for every chat message.
    """

    def __init__(self, mode: str, extra_tools: int | None = None):
        self.mode = mode
        self.log = logging.getLogger(f"agent.{mode}")
        self._extra_tools = extra_tools
        self._client: Client | None = None
        self._lock = asyncio.Lock()  # one agent run at a time per server
        self.mcp_tools: list = []
        self.tools: list[StructuredTool] = []

    @property
    def tool_names(self) -> list[str]:
        return [t.name for t in self.mcp_tools]

    async def __aenter__(self) -> "AgentSession":
        self._client = Client(server_transport(self.mode, self._extra_tools))
        await self._client.__aenter__()
        self.mcp_tools = await self._client.list_tools()
        self.tools = to_langchain_tools(self._client, self.mcp_tools)
        self.log.info(
            "MCP server started (stdio: python -m %s): %d tools exposed: %s",
            SERVER_MODULES[self.mode],
            len(self.mcp_tools),
            ", ".join(self.tool_names) if len(self.mcp_tools) <= 6 else f"{', '.join(self.tool_names[:6])}, ...",
        )
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._client is not None:
            await self._client.__aexit__(*exc)

    async def ask(
        self,
        messages: list[tuple[str, str]],
        model: BaseChatModel | None = None,
        chat: bool = False,
    ) -> RunResult:
        """Run the agent on a conversation ([("user", ...), ("assistant", ...), ...]) and track usage."""
        agent = build_agent(model or build_model(), self.tools, self.mode, chat)
        async with self._lock:
            self.log.info("run start: %d message(s), last: %r", len(messages), short(messages[-1][1], 90))
            started = time.perf_counter()
            out = await agent.ainvoke(
                {"messages": messages},
                config={"recursion_limit": get_settings().MAX_AGENT_STEPS, "callbacks": [StepLogger(self.mode)]},
            )
            elapsed = time.perf_counter() - started

        out_messages = out["messages"]
        usage = UsageTracker.from_messages(out_messages)
        t = usage.totals()
        self.log.info(
            "run done: %d LLM calls, %d tool calls, %s in (%s cached) / %s out, %.1fs",
            t["llm_calls"], t["tool_calls"], f"{t['input_tokens']:,}", f"{t['cached_input_tokens']:,}",
            f"{t['output_tokens']:,}", elapsed,
        )  # fmt: skip
        return RunResult(
            mode=self.mode,
            tools_exposed=self.tool_names,
            answer=_answer_text(out_messages[-1].content),
            usage=usage,
            elapsed_s=elapsed,
        )


async def run_mode(mode: str, task: str = TASK, model: BaseChatModel | None = None) -> RunResult:
    """One-shot run: open a session, ask `task`, close it.

    `model` can be injected (the tests pass a scripted fake model); by default it is built with
    init_chat_model from the settings in .env.
    """
    async with AgentSession(mode) as session:
        return await session.ask([("user", task)], model=model)
