"""The FastAPI app: real lifespan (both MCP servers start), scripted model for chat."""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent.ground_truth import expected_top5
from agent.verify import REFERENCE_CODE
from app.backend.api import app, get_model_factory
from tests.fakes import ScriptedChatModel


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # runs lifespan: starts the normal and Code Mode servers
        yield c


@pytest.fixture
def scripted(client):
    """Install a scripted model for one test."""

    def install(*messages: AIMessage) -> None:
        app.dependency_overrides[get_model_factory] = lambda: lambda: ScriptedChatModel(script=list(messages))

    yield install
    app.dependency_overrides.pop(get_model_factory, None)


def usage(inp: int, out: int) -> dict:
    return {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out}


def test_frontend_is_served_by_app_frontend(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Northwind Bank" in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/styles.css").status_code == 200


def test_api_routes_take_priority_over_the_frontend(client):
    assert client.get("/api/info").headers["content-type"].startswith("application/json")
    assert client.get("/docs").status_code == 200


def test_info_reports_tools_per_mode(client):
    body = client.get("/api/info").json()
    assert body["modes"]["normal"]["tools"] == 22
    assert body["modes"]["codemode"]["tools"] == 3
    assert body["model"].count(":") == 1


def test_chat_codemode_runs_the_agent_and_returns_usage(client, scripted):
    truth = expected_top5()
    answer = "Call list:\n\n| Customer | Ticket |\n|---|---|\n" + "\n".join(
        f"| {r['customer_id']} | {r['ticket']} |" for r in truth
    )
    scripted(
        AIMessage(
            content="",
            tool_calls=[{"name": "execute", "args": {"code": REFERENCE_CODE}, "id": "c1", "type": "tool_call"}],
            usage_metadata=usage(900, 350),
        ),
        AIMessage(content=answer, usage_metadata=usage(1600, 120)),
    )
    res = client.post("/api/chat", json={"mode": "codemode", "messages": [{"role": "user", "content": "call list?"}]})

    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "codemode"
    assert body["tools_exposed"] == 3
    assert body["usage"]["totals"]["input_tokens"] == 2500
    assert body["usage"]["totals"]["output_tokens"] == 470
    assert body["usage"]["totals"]["tool_calls"] == 1
    assert all(r["customer_id"] in body["answer"] for r in truth)


def test_chat_normal_mode_sees_all_tools(client, scripted):
    scripted(AIMessage(content="Hi there", usage_metadata=usage(50, 10)))
    res = client.post("/api/chat", json={"mode": "normal", "messages": [{"role": "user", "content": "hi"}]})
    assert res.status_code == 200
    assert res.json()["tools_exposed"] == 22


def test_chat_keeps_conversation_history(client, scripted):
    scripted(AIMessage(content="ok", usage_metadata=usage(10, 2)))
    res = client.post(
        "/api/chat",
        json={
            "messages": [
                {"role": "user", "content": "first question"},
                {"role": "assistant", "content": "first answer"},
                {"role": "user", "content": "follow-up"},
            ]
        },
    )
    assert res.status_code == 200


def test_chat_rejects_a_conversation_that_ends_with_the_assistant(client, scripted):
    scripted(AIMessage(content="never reached"))
    res = client.post("/api/chat", json={"messages": [{"role": "assistant", "content": "hello"}]})
    assert res.status_code == 422


def test_chat_rejects_unknown_mode_and_empty_messages(client):
    assert (
        client.post("/api/chat", json={"mode": "turbo", "messages": [{"role": "user", "content": "x"}]}).status_code
        == 422
    )
    assert client.post("/api/chat", json={"messages": []}).status_code == 422


def test_missing_api_key_gives_a_clear_503(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    res = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert res.status_code == 503
    assert "OPENAI_API_KEY" in res.json()["detail"]
    assert client.get("/api/info").json()["api_key_configured"] is False
