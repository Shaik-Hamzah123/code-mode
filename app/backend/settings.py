"""Typed, validated settings. Values come from environment variables or .env."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.backend.config import DEFAULT_DATA_DIR, PROJECT_ROOT

# Env var each provider SDK reads its key from (extend when you add a provider).
API_KEY_VARS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",  # .env also holds provider keys we don't model here
    )

    # Field names are UPPER_CASE so they read exactly like the .env variables they come from.
    # --- LLM (passed to langchain's init_chat_model) ---
    LLM_MODEL: str = "gpt-5-mini"
    LLM_PROVIDER: str = "openai"
    LLM_TEMPERATURE: float | None = None
    LLM_BASE_URL: str | None = None  # OpenAI-compatible endpoint (OpenRouter, Groq, Ollama, ...), provider=openai
    LLM_TIMEOUT: float = 120.0  # seconds per model request; a stalled request is cut off and retried
    LLM_KWARGS: dict[str, Any] = {}  # JSON in the env, e.g. extended-thinking config

    LOG_LEVEL: str = "INFO"  # DEBUG also logs tool arguments, scripts and result previews

    # --- Agent ---
    MAX_AGENT_STEPS: int = 60  # LangGraph recursion limit

    # --- MCP server ---
    EXTRA_TOOLS: int = 0
    CODEMODE_MAX_TOOL_CALLS: int = 500  # call_tool calls allowed per execute(); FastMCP's own default is 50
    DATA_DIR: Path = DEFAULT_DATA_DIR

    def missing_api_key(self) -> str | None:
        """Name of the env var that should hold the API key but is empty, or None if all is well."""
        var = API_KEY_VARS.get(self.LLM_PROVIDER)
        return var if var and not os.environ.get(var) else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
