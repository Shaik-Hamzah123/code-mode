"""The correct answer to prompts.TASK, computed straight from the data (no LLM, no MCP)."""

from mcp_servers import tools as t


def expected_top5() -> list[dict]:
    rows = []
    for cid in t.customers():
        tickets = t.open_tickets_90d(cid)
        loans = t._index("loans").get(cid)
        if tickets and loans and t.balance_drop_3m(cid) > 0.25:
            rows.append(
                {
                    "customer_id": cid,
                    "outstanding_loans": round(sum(loan["outstanding"] for loan in loans), 2),
                    "churn_risk": t.churn_score(cid)["churn_risk"],
                    "balance": t.balance_history(cid)[-1]["total_balance"],
                    "ticket": tickets[0]["category"],
                }
            )
    return sorted(rows, key=lambda r: -r["outstanding_loans"])[:5]


def score_answer(answer: str, truth: list[dict]) -> dict:
    """Crude but useful check: which expected customer IDs appear in the answer, and in order?"""
    positions = [answer.find(row["customer_id"]) for row in truth]
    found = [p for p in positions if p >= 0]
    return {
        "ids_found": len(found),
        "ids_expected": len(truth),
        "in_order": len(found) == len(truth) and found == sorted(found),
    }
