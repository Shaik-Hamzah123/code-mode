"""LLM-free validation of the retention scenario.

1. Runs the Python script a model would write in Code Mode (a single execute() call) and checks
   the result against agent.ground_truth.
2. Replays the same job as plain tool calls and measures how much raw tool output would have been
   pushed through the model's context in normal mode.
"""

import json

from fastmcp import Client

from agent.ground_truth import expected_top5
from agent.tools.mcp.transport import server_transport

# The kind of script a model writes for agent.prompts.TASK. Inside the Code Mode sandbox the only
# function available is call_tool(name, params). Dict results are returned as-is; list results are
# wrapped as {"result": [...]}.
REFERENCE_CODE = """
tix = (await call_tool("list_support_tickets", {"status": "open", "since_days": 90}))["result"]
first_ticket = {}
for t in tix:
    first_ticket.setdefault(t["customer_id"], t["category"])
rows = []
for cid, cat in first_ticket.items():
    h = (await call_tool("get_balance_history", {"customer_id": cid}))["result"]
    if (h[-4]["total_balance"] - h[-1]["total_balance"]) / h[-4]["total_balance"] > 0.25:
        rows.append((cid, cat, h[-1]["total_balance"]))
out = []
for cid, cat, bal in rows:
    loans = (await call_tool("list_customer_loans", {"customer_id": cid}))["result"]
    if loans:
        out.append({"customer_id": cid, "outstanding_loans": round(sum(l["outstanding"] for l in loans), 2),
                    "balance": bal, "ticket": cat})
out.sort(key=lambda r: -r["outstanding_loans"])
top = out[:5]
for r in top:
    r["churn_risk"] = (await call_tool("get_churn_risk", {"customer_id": r["customer_id"]}))["churn_risk"]
return top
"""

COMPARE_KEYS = ("customer_id", "outstanding_loans", "churn_risk", "balance", "ticket")


async def run_codemode_reference() -> list[dict]:
    async with Client(server_transport("codemode")) as client:
        res = await client.call_tool("execute", {"code": REFERENCE_CODE})
    return json.loads(res.content[0].text)


async def replay_normal_flow(truth: list[dict]) -> tuple[int, int, dict[str, int]]:
    """Same job as individual tool calls. Returns (calls, total_chars, chars_per_tool)."""
    calls, total, per_tool = 0, 0, {}
    async with Client(server_transport("normal")) as client:

        async def call(name: str, args: dict):
            nonlocal calls, total
            res = await client.call_tool(name, args)
            text = res.content[0].text if res.content else "[]"
            calls += 1
            total += len(text)
            per_tool[name] = per_tool.get(name, 0) + len(text)
            return json.loads(text)

        tickets = await call("list_support_tickets", {"status": "open", "since_days": 90})
        dropped = []
        for cid in {t["customer_id"] for t in tickets}:
            h = await call("get_balance_history", {"customer_id": cid})
            if (h[-4]["total_balance"] - h[-1]["total_balance"]) / h[-4]["total_balance"] > 0.25:
                dropped.append(cid)
        for cid in dropped:
            await call("list_customer_loans", {"customer_id": cid})
        for row in truth:
            await call("get_churn_risk", {"customer_id": row["customer_id"]})
    return calls, total, per_tool


async def verify() -> bool:
    truth = expected_top5()
    got = await run_codemode_reference()
    ok = len(got) == len(truth) and all(
        all(g[k] == t[k] for k in COMPARE_KEYS) for g, t in zip(got, truth, strict=True)
    )
    print(f"Code Mode reference script matches ground truth: {ok}")
    print(f"  1 execute() call -> {len(json.dumps(got))} chars returned to the model\n")

    calls, chars, per_tool = await replay_normal_flow(truth)
    tokens = chars // 4  # rough chars/4 estimate is enough for this display
    print(f"Normal mode, same job: {calls} tool calls, {chars:,} chars (~{tokens:,} tokens) of raw results")
    for name, n in per_tool.items():
        print(f"  {name:<22}{n:>7,} chars")
    return ok
