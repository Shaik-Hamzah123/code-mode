"""Token accounting and answer scoring."""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.ground_truth import expected_top5, score_answer
from agent.usage import UsageTracker


def ai(inp, out, calls=(), content="", reasoning=None):
    um = {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out}
    if reasoning is not None:
        um["output_token_details"] = {"reasoning": reasoning}
    return AIMessage(
        content=content,
        usage_metadata=um,
        tool_calls=[{"name": n, "args": {}, "id": f"id{i}", "type": "tool_call"} for i, n in enumerate(calls)],
    )


def test_tracker_sums_steps_and_tool_calls():
    msgs = [HumanMessage("q"), ai(100, 20, ["a", "b"]), ToolMessage("x" * 400, tool_call_id="id0"), ai(300, 50)]
    totals = UsageTracker.from_messages(msgs).totals()
    assert totals["llm_calls"] == 2
    assert totals["tool_calls"] == 2
    assert totals["input_tokens"] == 400
    assert totals["output_tokens"] == 70
    assert totals["total_tokens"] == 470
    assert totals["tool_result_tokens"] > 0


def test_reported_reasoning_tokens_are_used_as_is():
    totals = UsageTracker.from_messages([ai(10, 100, reasoning=60)]).totals()
    assert totals["reasoning_tokens"] == 60
    assert totals["reasoning_is_estimate"] is False


def test_reasoning_is_estimated_from_thinking_blocks_when_not_reported():
    content = [{"type": "thinking", "thinking": "x" * 400}, {"type": "text", "text": "done"}]
    totals = UsageTracker.from_messages([ai(10, 100, content=content)]).totals()
    assert totals["reasoning_tokens"] > 0
    assert totals["reasoning_is_estimate"] is True


def test_score_answer_checks_ids_and_order():
    truth = expected_top5()
    ids = [r["customer_id"] for r in truth]
    assert score_answer(" then ".join(ids), truth) == {
        "ids_found": len(ids),
        "ids_expected": len(ids),
        "in_order": True,
    }
    assert score_answer(" then ".join(reversed(ids)), truth)["in_order"] is False
    assert score_answer("nobody", truth)["ids_found"] == 0


def test_cached_tokens_are_tracked():
    from langchain_core.messages import AIMessage

    from agent.usage import UsageTracker

    msg = AIMessage(
        content="hi",
        usage_metadata={
            "input_tokens": 1000,
            "output_tokens": 10,
            "total_tokens": 1010,
            "input_token_details": {"cache_read": 800},
        },
    )
    t = UsageTracker.from_messages([msg]).totals()
    assert t["cached_input_tokens"] == 800 and t["input_tokens"] == 1000
