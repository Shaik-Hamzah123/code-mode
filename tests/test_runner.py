"""End-to-end: create_agent + MCP bridge + usage tracking, driven by a scripted model."""

from langchain_core.messages import AIMessage

from agent.ground_truth import expected_top5, score_answer
from agent.runner import run_mode
from agent.verify import REFERENCE_CODE
from tests.fakes import ScriptedChatModel


def _scripted_codemode_model() -> ScriptedChatModel:
    truth = expected_top5()
    answer = "Call list:\n" + "\n".join(f"{r['customer_id']} - {r['ticket']}" for r in truth)
    return ScriptedChatModel(
        script=[
            AIMessage(
                content="",
                tool_calls=[{"name": "execute", "args": {"code": REFERENCE_CODE}, "id": "call_1", "type": "tool_call"}],
                usage_metadata={"input_tokens": 900, "output_tokens": 350, "total_tokens": 1250},
            ),
            AIMessage(
                content=answer, usage_metadata={"input_tokens": 1600, "output_tokens": 120, "total_tokens": 1720}
            ),
        ]
    )


async def test_codemode_agent_runs_end_to_end_and_tracks_usage():
    result = await run_mode("codemode", model=_scripted_codemode_model())

    assert result.tools_exposed == ["search", "get_schema", "execute"]
    totals = result.usage.totals()
    assert totals["llm_calls"] == 2
    assert totals["tool_calls"] == 1
    assert totals["input_tokens"] == 2500
    assert totals["output_tokens"] == 470
    assert totals["tool_result_tokens"] > 0  # the execute() result came back through the model
    assert score_answer(result.answer, expected_top5()) == {"ids_found": 5, "ids_expected": 5, "in_order": True}


async def test_normal_agent_sees_every_tool():
    model = ScriptedChatModel(
        script=[
            AIMessage(
                content="nothing to do", usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
            )
        ]
    )
    result = await run_mode("normal", model=model)
    assert len(result.tools_exposed) == 22
    assert result.usage.totals()["llm_calls"] == 1


async def test_sandbox_error_is_returned_to_the_model_not_raised():
    """A Code Mode script that crashes must come back as a tool result so the model can retry."""
    bad = "x = 'abc'\nreturn x['k']"
    model = ScriptedChatModel(
        script=[
            AIMessage(
                content="", tool_calls=[{"name": "execute", "args": {"code": bad}, "id": "1", "type": "tool_call"}]
            ),
            AIMessage(content="recovered"),
        ]
    )
    result = await run_mode("codemode", model=model, task="go")
    assert result.answer == "recovered"


async def test_prefixed_tool_name_error_carries_a_hint():
    code = "return await call_tool('functions.list_overdue_loans', {})"
    model = ScriptedChatModel(
        script=[
            AIMessage(
                content="", tool_calls=[{"name": "execute", "args": {"code": code}, "id": "1", "type": "tool_call"}]
            ),
            AIMessage(content="done"),
        ]
    )
    result = await run_mode("codemode", model=model, task="go")
    assert result.answer == "done"


def test_with_hints():
    from agent.tools.bridge import with_hints

    assert "bare tool name" in with_hints("Exception: Unknown tool: functions.list_cards")
    assert "no parallel-call helper" in with_hints("Exception: Unknown tool: multi_tool_use.parallel")
    assert "exact names" in with_hints("Exception: Unknown tool: made_up_tool")
    assert "await call_tool" in with_hints("AttributeError: 'coroutine' object has no attribute 'get'")
    assert "no imports" in with_hints("ImportError: cannot import name 'x'")
    assert with_hints("Some other error") == "Some other error"  # no hint when nothing matches


def test_prompts_load_from_md_files():
    from agent.prompts import load_prompt, system_prompt_for

    base = load_prompt("base")
    normal, codemode = system_prompt_for("normal"), system_prompt_for("codemode")
    assert normal.startswith(base) and codemode.startswith(base)  # same persona and rules in both agents
    assert "await call_tool" in codemode and "await call_tool" not in normal
    chat = system_prompt_for("normal", chat=True)
    assert chat.startswith(normal) and "Markdown" in chat


def test_normalize_args_strips_functions_prefix():
    from agent.tools.bridge import normalize_args, with_hints

    assert normalize_args("get_schema", {"tools": ["functions.get_churn_risk", "list_cards"]}) == {
        "tools": ["get_churn_risk", "list_cards"]
    }
    code = "a = await call_tool('functions.list_cards', {})\nb = await call_tool(" + '"functions.get_engagement", {})'
    out = normalize_args("execute", {"code": code})["code"]
    assert "functions." not in out and "call_tool('list_cards'" in out
    assert normalize_args("search", {"query": "x"}) == {"query": "x"}
    assert "exact tool names" in with_hints("Tools not found: x")


def test_call_limit_hint_and_typed_schema():
    from agent.tools.bridge import with_hints

    assert "batches" in with_hints("Exception: Tool call limit exceeded: at most 50 call_tool() invocations")


async def test_get_schema_lists_real_return_fields():
    from fastmcp import Client

    from agent.tools.mcp.transport import server_transport

    async with Client(server_transport("codemode")) as c:
        res = await c.call_tool("get_schema", {"tools": ["get_churn_risk"]})
    assert "`churn_risk`" in res.content[0].text and "`value`" not in res.content[0].text


async def test_more_than_128_parallel_tool_calls_are_capped_not_fatal():
    """OpenAI rejects >128 tool calls in one message; the run must continue with the first 128."""
    calls = [
        {"name": "get_credit_score", "args": {"customer_id": "C0001"}, "id": f"c{i}", "type": "tool_call"}
        for i in range(300)
    ]
    model = ScriptedChatModel(
        script=[
            AIMessage(
                content="",
                tool_calls=calls,
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            ),
            AIMessage(content="done"),
        ]
    )
    result = await run_mode("normal", model=model, task="go")
    assert result.answer == "done"
    assert result.usage.totals()["tool_calls"] == 128
    assert result.usage.totals()["input_tokens"] == 10  # usage survived the message rewrite


async def test_transient_model_error_is_retried():
    class FlakyModel(ScriptedChatModel):
        failures: int = 1

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.failures:
                self.failures -= 1
                raise TimeoutError("simulated API timeout")
            return super()._generate(messages, stop, run_manager, **kwargs)

    model = FlakyModel(script=[AIMessage(content="ok after retry")])
    result = await run_mode("normal", model=model, task="go")
    assert result.answer == "ok after retry"


def test_writes_and_execute_are_never_retried():
    from agent.middleware import agent_middleware

    class T:
        def __init__(self, name):
            self.name = name

    tool_retry = agent_middleware(
        [T("get_credit_score"), T("apply_for_loan"), T("apply_for_investment"), T("execute")]
    )[2]
    assert [t if isinstance(t, str) else t.name for t in tool_retry._tool_filter] == ["get_credit_score"]


def test_base_url_is_passed_to_the_model(monkeypatch):
    from agent.agent import build_model
    from app.backend.settings import get_settings

    monkeypatch.setenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    get_settings.cache_clear()
    try:
        assert build_model().openai_api_base == "https://openrouter.ai/api/v1"
    finally:
        get_settings.cache_clear()


async def test_codemode_call_budget_comes_from_settings(monkeypatch):
    """A script with more than FastMCP's default 50 call_tool calls must run (the budget defaults to 500)."""
    from fastmcp import Client

    from agent.tools.mcp.transport import server_transport

    code = (
        "n = 0\nfor i in range(80):\n"
        "    await call_tool('get_credit_score', {'customer_id': 'C0001'})\n"
        "    n += 1\nreturn n"
    )
    async with Client(server_transport("codemode")) as c:
        res = await c.call_tool("execute", {"code": code})
    assert res.content[0].text.strip() == "80"
