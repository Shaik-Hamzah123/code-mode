"""Agent middleware: a cap on parallel tool calls, and retries for flaky infrastructure."""

import logging

from langchain.agents.middleware import ModelRetryMiddleware, ToolRetryMiddleware, after_model
from langchain_core.tools import StructuredTool

log = logging.getLogger(__name__)

MAX_TOOL_CALLS_PER_STEP = 128  # OpenAI rejects a single assistant message with more tool calls than this


@after_model
def cap_parallel_tool_calls(state, runtime):
    """Keep one model step to at most 128 tool calls.

    gpt-5-mini answers "fetch transactions for every customer" with 300 parallel `list_transactions` calls, and the
    OpenAI API then fails the whole run ("tool_calls: array too long, maximum length 128"). We execute the first 128
    and tell the model, in its own message, that the rest were not run, so it requests them in the next step.
    """
    last = state["messages"][-1]
    calls = getattr(last, "tool_calls", None) or []
    if len(calls) <= MAX_TOOL_CALLS_PER_STEP:
        return None
    note = (
        f"[Only the first {MAX_TOOL_CALLS_PER_STEP} of the {len(calls)} tool calls requested in this step were run. "
        f"Request the remaining {len(calls) - MAX_TOOL_CALLS_PER_STEP} in the next step.]"
    )
    content = f"{last.content}\n{note}".strip() if isinstance(last.content, str) else last.content
    log.warning("model requested %d tool calls in one step; running the first %d", len(calls), MAX_TOOL_CALLS_PER_STEP)
    # Same id: the messages reducer replaces the original. model_copy keeps usage_metadata for token tracking.
    return {"messages": [last.model_copy(update={"tool_calls": calls[:MAX_TOOL_CALLS_PER_STEP], "content": content})]}


def agent_middleware(tools: list[StructuredTool]) -> list:
    """Cap on parallel tool calls, plus retries for flaky infrastructure (never for the model's own mistakes).

    - Model calls: up to 3 retries with exponential backoff for rate limits, timeouts and 5xx errors. If they are
      all used up the run fails loudly (a 502 in the chatbot) instead of returning a fake "error" answer.
    - Tool calls: up to 2 retries, only for transport errors (timeout, connection reset) and only for read-only tools.
      Writes (`apply_for_*`) and `execute` (a script may contain writes) are never retried, so a timeout cannot
      submit an application twice. Failures the model can fix itself (a bad script, wrong arguments) are handed to
      it by the bridge as normal tool results and are not retried here.
    """
    safe = [t.name for t in tools if t.name != "execute" and not t.name.startswith("apply_for_")]
    return [
        cap_parallel_tool_calls,
        ModelRetryMiddleware(max_retries=3, initial_delay=1.0, on_failure="error"),
        ToolRetryMiddleware(
            max_retries=2, tools=safe, retry_on=(TimeoutError, ConnectionError, OSError), initial_delay=0.5
        ),
    ]
