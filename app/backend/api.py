"""FastAPI app: a JSON chat API plus the static chatbot page.

    make web          # http://127.0.0.1:8000

Both MCP servers (normal and Code Mode) are started once at startup and kept alive, so each chat
message only pays for the LLM calls, not for launching a server.

Routes
    GET  /api/info    model, whether an API key is configured, tools exposed per mode
    POST /api/chat    {mode, messages} -> {answer, usage, elapsed_s, ...}
    GET  /docs        interactive API docs
    GET  /            the chatbot (served from app/frontend/ with app.frontend())
"""

import logging
from collections.abc import Callable
from contextlib import AsyncExitStack, asynccontextmanager
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from langchain_core.language_models import BaseChatModel
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, Field, model_validator

from agent.agent import build_model
from agent.logs import setup_logging
from agent.runner import AgentSession
from app.backend.config import FRONTEND_DIR, MODES
from app.backend.settings import get_settings

setup_logging(get_settings().LOG_LEVEL)
log = logging.getLogger("bank-chat")


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncExitStack() as stack:
        app.state.sessions = {mode: await stack.enter_async_context(AgentSession(mode)) for mode in MODES}
        yield


app = FastAPI(title="Northwind Bank RM Assistant", lifespan=lifespan)


# ------------------------------------------------------------------ schemas
class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    mode: Literal["normal", "codemode"] = "codemode"
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def last_message_is_from_user(self) -> "ChatRequest":
        if self.messages[-1].role != "user":
            raise ValueError("the last message must come from the user")
        return self


class ChatResponse(BaseModel):
    mode: str
    answer: str
    elapsed_s: float
    tools_exposed: int
    usage: dict[str, Any]


# ------------------------------------------------------------------ model dependency
@lru_cache
def _default_model() -> BaseChatModel:
    return build_model()


def load_model() -> BaseChatModel:
    """Build (once) the chat model, or raise a clear 503 if it can't be created."""
    settings = get_settings()
    if var := settings.missing_api_key():
        raise HTTPException(
            status_code=503,
            detail=f"{var} is not set. Add it to .env (see .env.example) and restart the server.",
        )
    try:
        return _default_model()
    except Exception as exc:  # bad model name, missing provider package, ...
        raise HTTPException(status_code=503, detail=f"Could not create the model: {exc}") from exc


def get_model_factory() -> Callable[[], BaseChatModel]:
    """Dependency returning a *factory*, not a model.

    The model is created inside the route, after the request body has been validated. If it were
    resolved as a dependency itself, a missing API key would turn every malformed request into a
    503 instead of the 422 it deserves. Tests override this with app.dependency_overrides.
    """
    return load_model


# ------------------------------------------------------------------ routes
@app.get("/api/info")
async def info(request: Request) -> dict[str, Any]:
    settings = get_settings()
    sessions: dict[str, AgentSession] = request.app.state.sessions
    return {
        "model": f"{settings.LLM_PROVIDER}:{settings.LLM_MODEL}",
        "api_key_configured": settings.missing_api_key() is None,
        "api_key_var": settings.missing_api_key(),
        "modes": {m: {"tools": len(s.tool_names), "tool_names": s.tool_names} for m, s in sessions.items()},
    }


@app.post("/api/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    request: Request,
    model_factory: Annotated[Callable[[], BaseChatModel], Depends(get_model_factory)],
) -> ChatResponse:
    model = model_factory()  # after body validation, so a bad request is a 422 even without an API key
    session: AgentSession = request.app.state.sessions[req.mode]
    try:
        result = await session.ask(
            [(m.role, m.content) for m in req.messages],
            model=model,
            chat=True,
        )
    except GraphRecursionError as exc:
        log.warning("agent hit the step limit (MAX_AGENT_STEPS)")
        raise HTTPException(
            status_code=502,
            detail=(
                "The assistant used up its step budget without finishing (it kept retrying failing tool calls). "
                "Try rephrasing, or raise MAX_AGENT_STEPS in .env."
            ),
        ) from exc
    except Exception as exc:
        log.exception("agent run failed")
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {str(exc)[:300]}") from exc
    return ChatResponse(
        mode=result.mode,
        answer=result.answer,
        elapsed_s=round(result.elapsed_s, 1),
        tools_exposed=len(result.tools_exposed),
        usage=result.usage.to_dict(),
    )


# Mounted last, and API routes always win: FastAPI only looks at frontend files when no route matches.
app.frontend("/", directory=FRONTEND_DIR)
