"""Token accounting for agent runs.

Tracks, per LLM call: input tokens, output tokens and reasoning tokens. It also counts the tokens
of raw tool results that were fed back through the model, which is the "intermediate results"
cost that Code Mode is designed to avoid.

Notes on reasoning tokens
-------------------------
* If the provider reports them separately (usage_metadata["output_token_details"]["reasoning"],
  e.g. OpenAI o-series) we use that number.
* Anthropic folds thinking tokens into output_tokens and does not report them separately. If the
  response contains `thinking` blocks we ESTIMATE them from their text (chars / 4) and flag the
  figure as an estimate. Either way, reasoning is a subset of output, not an addition to it.
"""

from dataclasses import asdict, dataclass, field
from typing import Any

import tiktoken
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

try:
    _ENC = tiktoken.get_encoding("cl100k_base")
    TOKENIZER = "tiktoken cl100k_base (approximate for non-OpenAI models)"

    def count_tokens(text: str) -> int:
        return len(_ENC.encode(text))

except Exception:  # e.g. no network to download the vocab file
    TOKENIZER = "ESTIMATE: chars/4 (tiktoken vocabulary unavailable)"

    def count_tokens(text: str) -> int:
        return len(text) // 4


def _text_of(content: Any) -> str:
    """Flatten LangChain message content (str or list of blocks) to plain text."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "\n".join(parts)


def _thinking_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(b.get("thinking", "") for b in content if isinstance(b, dict) and b.get("type") == "thinking")
    return ""


@dataclass
class StepUsage:
    step: int
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    reasoning_estimated: bool
    cached_tokens: int = 0  # part of input_tokens served from the provider's prompt cache (billed at a discount)
    tool_calls: list[str] = field(default_factory=list)


@dataclass
class UsageTracker:
    steps: list[StepUsage] = field(default_factory=list)
    tool_result_tokens: int = 0

    # ---- recording ----
    def record_ai(self, msg: AIMessage) -> None:
        um = msg.usage_metadata or {}
        reported = (um.get("output_token_details") or {}).get("reasoning", 0) or 0
        estimated = False
        reasoning = reported
        if not reported:
            thinking = _thinking_text(msg.content)
            if thinking:
                reasoning, estimated = count_tokens(thinking), True
        self.steps.append(
            StepUsage(
                step=len(self.steps) + 1,
                input_tokens=um.get("input_tokens", 0),
                output_tokens=um.get("output_tokens", 0),
                reasoning_tokens=reasoning,
                reasoning_estimated=estimated,
                cached_tokens=(um.get("input_token_details") or {}).get("cache_read", 0) or 0,
                tool_calls=[tc["name"] for tc in (msg.tool_calls or [])],
            )
        )

    def record_tool(self, msg: ToolMessage) -> None:
        self.tool_result_tokens += count_tokens(_text_of(msg.content))

    @classmethod
    def from_messages(cls, messages: list[BaseMessage]) -> "UsageTracker":
        tracker = cls()
        for m in messages:
            if isinstance(m, AIMessage) and m.usage_metadata:
                tracker.record_ai(m)
            elif isinstance(m, ToolMessage):
                tracker.record_tool(m)
        return tracker

    # ---- reporting ----
    def totals(self) -> dict[str, Any]:
        inp = sum(s.input_tokens for s in self.steps)
        out = sum(s.output_tokens for s in self.steps)
        return {
            "llm_calls": len(self.steps),
            "tool_calls": sum(len(s.tool_calls) for s in self.steps),
            "input_tokens": inp,
            "output_tokens": out,
            "cached_input_tokens": sum(s.cached_tokens for s in self.steps),
            "reasoning_tokens": sum(s.reasoning_tokens for s in self.steps),
            "reasoning_is_estimate": any(s.reasoning_estimated for s in self.steps),
            "total_tokens": inp + out,
            "tool_result_tokens": self.tool_result_tokens,
        }

    def format_steps(self) -> str:
        lines = [f"{'step':>4} | {'input':>9} | {'output':>7} | {'reasoning':>10} | {'cached':>8} | tool calls"]
        for s in self.steps:
            mark = "~" if s.reasoning_estimated else " "
            calls = ", ".join(s.tool_calls) or "(final answer)"
            lines.append(
                f"{s.step:>4} | {s.input_tokens:>9,} | {s.output_tokens:>7,} | {mark}{s.reasoning_tokens:>9,} |"
                f" {s.cached_tokens:>8,} | {calls}"
            )
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"totals": self.totals(), "steps": [asdict(s) for s in self.steps]}
