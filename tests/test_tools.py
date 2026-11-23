"""Unit tests for the data layer and business logic (no MCP, no LLM)."""

from mcp_servers import tools as t


def test_every_resource_file_loads():
    for name in ("meta", "customers", "engagement", "accounts", "transactions", "loans", "cards", "tickets"):
        assert t.load(name)


def test_balance_history_has_six_months_oldest_first():
    cid = next(iter(t.customers()))
    h = t.balance_history(cid)
    assert len(h) == 6
    assert [m["month"] for m in h] == sorted(m["month"] for m in h)


def test_churn_score_is_a_probability_with_drivers():
    for cid in list(t.customers())[:25]:
        s = t.churn_score(cid)
        assert 0.0 <= s["churn_risk"] <= 1.0
        assert isinstance(s["drivers"], list)


def test_churn_is_higher_for_visibly_unhappy_customers():
    scores = {cid: t.churn_score(cid)["churn_risk"] for cid in t.customers()}
    unhappy = [
        scores[c]
        for c in t.customers()
        if not t.engagement(c)["salary_credited_last_month"] and t.balance_drop_3m(c) > 0.25
    ]
    happy = [
        scores[c]
        for c in t.customers()
        if t.engagement(c)["salary_credited_last_month"] and t.balance_drop_3m(c) < 0.05
    ]
    assert unhappy and happy
    assert sum(unhappy) / len(unhappy) > sum(happy) / len(happy) + 0.2


def test_open_tickets_only_counts_recent_open_ones():
    for tk in t.load("tickets"):
        if tk["status"] == "resolved":
            assert tk not in t.open_tickets_90d(tk["customer_id"])


def test_loan_application_approved_and_declined():
    from mcp_servers import tools

    tools.reset_applications()
    rich = max(tools.load("customers"), key=lambda c: (c["credit_score"], c["monthly_income"]))["customer_id"]
    ok = tools.submit_loan_application(rich, "personal", 1000, 24)
    assert ok["status"] == "approved" and ok["application_id"] == "LA00001"
    big = tools.submit_loan_application(rich, "mortgage", 50_000_000, 12)
    assert big["status"] == "declined" and "headroom" in big["reason"]
    low = min(tools.load("customers"), key=lambda c: c["credit_score"])["customer_id"]
    assert tools.submit_loan_application(low, "auto", 1000, 12)["status"] == "declined"
    tools.reset_applications()


def test_investment_application_and_validation():
    import pytest

    from mcp_servers import tools

    tools.reset_applications()
    cid = "C0001"
    balance = sum(a["balance"] for a in tools.load("accounts") if a["customer_id"] == cid)
    assert tools.submit_investment_application(cid, "bond_fund", balance / 2)["status"] == "accepted"
    assert tools.submit_investment_application(cid, "equity_fund", balance * 10)["status"] == "rejected"
    with pytest.raises(ValueError):
        tools.submit_investment_application(cid, "lottery", 10)
    with pytest.raises(ValueError):
        tools.submit_loan_application(cid, "yacht", 10, 12)
    tools.reset_applications()
