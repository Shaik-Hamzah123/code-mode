"""A scripted chat model so the full create_agent + MCP flow can be tested without an API key."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedChatModel(BaseChatModel):
    """Replays a fixed list of AIMessages, one per LLM call."""

    script: list[Any]
    cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # the agent calls this; tools are ignored
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        msg: AIMessage = self.script[self.cursor]
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])
