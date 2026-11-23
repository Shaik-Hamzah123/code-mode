"""Readable progress logs for an agent run: MCP server start, each LLM step, each tool call.

    INFO  agent.codemode | run start: 1 message(s): 'Give me a full picture of C0017...'
    INFO  agent.codemode | step 1 LLM  in=538 out=39 -> search
    INFO  agent.codemode | tool search     start args={'query': 'customer profile'}
    INFO  agent.codemode | tool search     done  412 chars in 3 ms
    INFO  agent.codemode | run done: 3 LLM calls, 2 tool calls, 6,396 in / 3,089 out, 35.8s

Set LOG_LEVEL=DEBUG to also see full tool arguments and result previews.
"""

import logging
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler

_FORMAT = "%(asctime)s %(levelname)-5s %(name)-14s | %(message)s"


def setup_logging(level: str = "INFO") -> None:
    """Attach one stderr handler to the `agent` loggers (idempotent; leaves uvicorn's logging alone)."""
    root = logging.getLogger("agent")
    root.setLevel(level.upper())
    if not root.handlers:
        handler = logging.StreamHandler()  # stderr: stdout is reserved for the MCP protocol in server processes
        handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%H:%M:%S"))
        root.addHandler(handler)
        root.propagate = False


def short(value: Any, limit: int = 140) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class StepLogger(AsyncCallbackHandler):
    """LangChain callback: one log line per LLM step and per tool call, in the order they happen."""

    def __init__(self, mode: str):
        self.log = logging.getLogger(f"agent.{mode}")
        self.step = 0
        self._tools: dict[UUID, tuple[str, float]] = {}

    async def on_llm_end(self, response, **kwargs: Any) -> None:
        msg = getattr(response.generations[0][0], "message", None)
        self.step += 1
        usage = getattr(msg, "usage_metadata", None) or {}
        calls = [tc["name"] for tc in (getattr(msg, "tool_calls", None) or [])]
        counted = f"{len(calls)}x " if len(calls) > 1 else ""
        names = ", ".join(sorted(set(calls)))
        outcome = f"{counted}{names}" if calls else "final answer"
        self.log.info(
            "step %d LLM  in=%s out=%s -> %s",
            self.step,
            usage.get("input_tokens", "?"),
            usage.get("output_tokens", "?"),
            outcome,
        )

    async def on_tool_start(self, serialized: dict, input_str: str, *, run_id: UUID, **kwargs: Any) -> None:
        name = serialized.get("name", "?")
        self._tools[run_id] = (name, time.perf_counter())
        args = kwargs.get("inputs") or input_str
        if name == "execute" and isinstance(args, dict):
            code = str(args.get("code", ""))
            self.log.info("tool %-22s start (script, %d lines)", name, code.count("\n") + 1)
            self.log.debug("script:\n%s", code)
        else:
            self.log.info("tool %-22s start args=%s", name, short(args))

    async def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        name, started = self._tools.pop(run_id, ("?", time.perf_counter()))
        text = str(getattr(output, "content", output))
        ms = (time.perf_counter() - started) * 1000
        if text.startswith(("Error calling tool", "Tools not found")):  # failures handed back to the model as results
            self.log.warning("tool %-22s FAILED in %.0f ms (model will retry): %s", name, ms, short(text, 300))
        else:
            self.log.info("tool %-22s done  %d chars in %.0f ms", name, len(text), ms)
            self.log.debug("result: %s", short(text, 400))

    async def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        name, started = self._tools.pop(run_id, ("?", time.perf_counter()))
        self.log.warning(
            "tool %-22s FAILED in %.0f ms: %s", name, (time.perf_counter() - started) * 1000, short(error, 300)
        )
