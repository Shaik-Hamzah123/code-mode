"""Where the agent is made: the chat model, then `create_agent` with its tools, system prompt and middleware."""

from typing import Any

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import StructuredTool

from agent.middleware import agent_middleware
from agent.prompts import system_prompt_for
from app.backend.settings import get_settings


def build_model() -> BaseChatModel:
    """The chat model from the LLM_* settings (any provider langchain's init_chat_model supports)."""
    s = get_settings()
    kwargs: dict[str, Any] = {"timeout": s.LLM_TIMEOUT, **s.LLM_KWARGS}  # LLM_KWARGS can override the timeout
    if s.LLM_BASE_URL:
        kwargs["base_url"] = s.LLM_BASE_URL
    if s.LLM_TEMPERATURE is not None:
        kwargs["temperature"] = s.LLM_TEMPERATURE
    return init_chat_model(s.LLM_MODEL, model_provider=s.LLM_PROVIDER, **kwargs)


def build_agent(model: BaseChatModel, tools: list[StructuredTool], mode: str, chat: bool = False):
    """The agent for one mode: model + that mode's tools + its system prompt + retries and the tool-call cap."""
    return create_agent(
        model,
        tools,
        system_prompt=system_prompt_for(mode, chat),
        middleware=agent_middleware(tools),
    )
