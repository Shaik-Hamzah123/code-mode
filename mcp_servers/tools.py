"""The bank API, shared by both servers.

normal_server.py and codemode_server.py both call `register_tools(mcp)`, so the model sees the
same underlying tools either way. The only difference is how they are exposed.

Each tool reads one JSON resource from data/:

    search_customers, get_customer_profile, get_credit_score,
    get_loan_eligibility                           -> customers.json
    get_engagement                                 -> engagement.json
    list_accounts, get_balance_history             -> accounts.json
    list_transactions, search_transactions         -> transactions.json
    list_customer_loans, list_overdue_loans,
    get_debt_summary                               -> loans.json
    list_cards                                     -> cards.json
    list_support_tickets                           -> tickets.json
    get_churn_risk                                 -> engagement + accounts + tickets
    list_fixed_deposits                            -> deposits.json
    list_standing_orders                           -> standing_orders.json
    list_branches                                  -> branches.json
    get_segment_summary                            -> customers.json
    apply_for_loan, apply_for_investment,
    list_applications                              -> in memory only (never written to data/)

The plain functions near the top (balance_history, churn_score, ...) are reused by the tests
and by agent/ground_truth.py to compute the correct answer independently of any LLM.
"""

import json
import math
from datetime import date, timedelta
from functools import cache
from typing import Any, NotRequired

from fastmcp import FastMCP
from typing_extensions import TypedDict

from app.backend.settings import get_settings


# ------------------------------------------------------------------ data access
@cache
def load(resource: str) -> Any:
    """Read data/<resource>.json (cached for the life of the process)."""
    return json.loads((get_settings().DATA_DIR / f"{resource}.json").read_text())


@cache
def _index(resource: str) -> dict[str, list[dict]]:
    """Group a list resource by customer_id."""
    out: dict[str, list[dict]] = {}
    for row in load(resource):
        out.setdefault(row["customer_id"], []).append(row)
    return out


def as_of() -> date:
    return date.fromisoformat(load("meta")["as_of"])


def customers() -> dict[str, dict]:
    return {c["customer_id"]: c for c in load("customers")}


def engagement(cid: str) -> dict:
    return next(e for e in load("engagement") if e["customer_id"] == cid)


# --------------------------------------------------------------- business logic
def balance_history(cid: str) -> list[dict]:
    """Month-end total balance across all accounts, oldest to newest."""
    hist = [a["balance_history"] for a in _index("accounts")[cid]]
    return [
        {"month": hist[0][k]["month"], "total_balance": round(sum(h[k]["balance"] for h in hist), 2)}
        for k in range(len(hist[0]))
    ]


def open_tickets_90d(cid: str) -> list[dict]:
    today = as_of()
    return [
        t
        for t in _index("tickets").get(cid, [])
        if t["status"] == "open" and (today - date.fromisoformat(t["created"])).days <= 90
    ]


def balance_drop_3m(cid: str) -> float:
    """Fractional fall in total balance between three months ago and now."""
    h = balance_history(cid)
    return (h[-4]["total_balance"] - h[-1]["total_balance"]) / h[-4]["total_balance"]


def churn_score(cid: str) -> dict:
    """Transparent heuristic, not a trained model: a logistic over a few behavioural signals."""
    e = engagement(cid)
    drop = max(0.0, balance_drop_3m(cid))
    n_open = len(open_tickets_90d(cid))
    z = (
        -2.4
        + 0.06 * e["days_since_last_login"]
        - 0.04 * e["logins_last_30d"]
        + (1.1 if not e["salary_credited_last_month"] else 0.0)
        + 0.5 * n_open
        + 3.0 * drop
    )
    drivers = []
    if not e["salary_credited_last_month"]:
        drivers.append("salary no longer credited")
    if drop > 0.15:
        drivers.append(f"balance down {drop:.0%} in 3 months")
    if n_open:
        drivers.append(f"{n_open} open ticket(s)")
    if e["days_since_last_login"] > 20:
        drivers.append(f"no login for {e['days_since_last_login']} days")
    return {"customer_id": cid, "churn_risk": round(1 / (1 + math.exp(-z)), 2), "drivers": drivers}


def loan_headroom(cid: str) -> float:
    """Extra monthly payment a customer can afford: 40% of income minus what they already pay on loans."""
    paying = sum(loan["monthly_payment"] for loan in _index("loans").get(cid, []))
    return max(0.0, customers()[cid]["monthly_income"] * 0.4 - paying)


LOAN_TYPES = ["auto", "education", "mortgage", "personal"]
INVESTMENT_PRODUCTS = {  # product -> (indicative annual return %, risk)
    "fixed_deposit": (4.5, "low"),
    "bond_fund": (5.2, "low-medium"),
    "equity_fund": (8.0, "high"),
    "retirement_account": (6.5, "medium"),
}

# Applications submitted through the tools live in memory, per server process. They are never written to data/,
# so the seeded dataset (and the ground truth) cannot change; they reset when the server restarts.
_APPLICATIONS: list[dict] = []


def reset_applications() -> None:
    _APPLICATIONS.clear()


def _record(kind: str, cid: str, status: str, **fields: Any) -> dict:
    app = {
        "application_id": f"{'LA' if kind == 'loan' else 'IA'}{len(_APPLICATIONS) + 1:05d}",
        "type": kind,
        "customer_id": cid,
        "status": status,
        "submitted": str(as_of()),
        **fields,
    }
    _APPLICATIONS.append(app)
    return app


def submit_loan_application(cid: str, loan_type: str, amount: float, term_months: int) -> dict:
    if loan_type not in LOAN_TYPES:
        raise ValueError(f"loan_type must be one of {LOAN_TYPES}")
    if amount <= 0 or term_months <= 0:
        raise ValueError("amount and term_months must be positive")
    score = customers()[cid]["credit_score"]
    rate = round(max(4.5, 14.0 - (score - 500) / 50), 2)  # better credit, lower rate
    monthly = amount / term_months if rate == 0 else amount * (rate / 1200) / (1 - (1 + rate / 1200) ** -term_months)
    monthly = round(monthly, 2)
    headroom = loan_headroom(cid)
    if score < 650:
        status, reason = "declined", f"credit score {score} is below the 650 minimum"
    elif monthly > headroom:
        status, reason = "declined", f"monthly payment {monthly} exceeds affordable headroom {round(headroom, 2)}"
    else:
        status, reason = "approved", "meets credit and affordability checks"
    return _record(
        "loan", cid, status, loan_type=loan_type, amount=amount, term_months=term_months,
        interest_rate_pct=rate, monthly_payment=monthly, reason=reason,
    )  # fmt: skip


def submit_investment_application(cid: str, product: str, amount: float) -> dict:
    if product not in INVESTMENT_PRODUCTS:
        raise ValueError(f"product must be one of {sorted(INVESTMENT_PRODUCTS)}")
    if amount <= 0:
        raise ValueError("amount must be positive")
    customers()[cid]  # unknown id -> KeyError, like the other tools
    available = sum(a["balance"] for a in _index("accounts").get(cid, []))
    ret, risk = INVESTMENT_PRODUCTS[product]
    if amount > available:
        status, reason = "rejected", f"amount exceeds available balance {round(available, 2)}"
    else:
        status, reason = "accepted", "funds will be moved from the customer's accounts"
    return _record(
        "investment", cid, status, product=product, amount=amount,
        indicative_annual_return_pct=ret, risk=risk, reason=reason,
    )  # fmt: skip


# ------------------------------------------------------------------ result shapes
# Typed returns make the schema models see (get_schema -> "Returns") list the real fields. With a bare `dict`
# it says `value (object)`, and gpt-5-mini then wrote `result.get('value')` and silently got nothing.
class Profile(TypedDict):
    customer_id: str
    name: str
    email: str
    age: int
    city: str
    segment: str
    joined: str
    monthly_income: float
    credit_score: int


class ChurnRisk(TypedDict):
    customer_id: str
    churn_risk: float
    drivers: list[str]


class CreditScore(TypedDict):
    customer_id: str
    credit_score: int


class Engagement(TypedDict):
    customer_id: str
    logins_last_30d: int
    days_since_last_login: int
    salary_credited_last_month: bool


class DebtSummary(TypedDict):
    customer_id: str
    total_outstanding: float
    total_monthly_payment: float
    debt_to_income: float


class LoanEligibility(TypedDict):
    customer_id: str
    eligible: bool
    max_additional_monthly_payment: float


class SegmentSummary(TypedDict):
    segment: str
    customers: int
    avg_monthly_income: float
    avg_credit_score: int


class Application(TypedDict):
    application_id: str
    type: str
    customer_id: str
    status: str
    submitted: str
    reason: str
    amount: float
    loan_type: NotRequired[str]
    term_months: NotRequired[int]
    interest_rate_pct: NotRequired[float]
    monthly_payment: NotRequired[float]
    product: NotRequired[str]
    indicative_annual_return_pct: NotRequired[float]
    risk: NotRequired[str]


# ------------------------------------------------------------------ MCP tools
DEPARTMENTS = ["compliance", "treasury", "fraud", "kyc", "marketing", "collections", "branch_ops", "wealth"]


def register_tools(mcp: FastMCP) -> None:
    """Attach every bank tool (plus optional padding tools) to the given FastMCP server."""

    @mcp.tool
    def search_customers(segment: str | None = None, city: str | None = None, limit: int = 50) -> list[dict]:
        """Search customers by segment (student, retail, premium, small_business) and/or city.
        Both filters are optional and combine with AND; with neither it lists everyone. Returns a lightweight row
        per customer (customer_id such as "C0024", name, segment, city), capped at `limit` rows (default 50).
        Use it to find customer ids, then call the per-customer tools for detail."""
        rows = [
            c
            for c in load("customers")
            if (segment is None or c["segment"] == segment) and (city is None or c["city"] == city)
        ]
        return [{k: c[k] for k in ("customer_id", "name", "segment", "city")} for c in rows[:limit]]

    @mcp.tool
    def get_customer_profile(customer_id: str) -> Profile:
        """Get one customer's full profile by customer_id (for example "C0024"): name, email, age, city,
        segment, join date, monthly income and credit score. Use it for identity and demographic questions."""
        return customers()[customer_id]

    @mcp.tool
    def list_accounts(customer_id: str) -> list[dict]:
        """List a customer's deposit accounts (checking and savings) with account_id, type and current
        balance. Use it for "how much does the customer hold" questions; for trends use get_balance_history."""
        return [{k: a[k] for k in ("account_id", "type", "balance")} for a in _index("accounts").get(customer_id, [])]

    @mcp.tool
    def get_balance_history(customer_id: str) -> list[dict]:
        """Month-end total balance across all of a customer's accounts for the last 6 months, ordered
        oldest to newest, as [{month: "YYYY-MM", total_balance}]. Use it to spot falling or growing balances and to
        compute the change between two months."""
        return balance_history(customer_id)

    @mcp.tool
    def list_transactions(customer_id: str, days: int = 90, category: str | None = None) -> list[dict]:
        """List a customer's checking-account transactions from the last `days` days (default 90), in
        stored order. Each row has date, type (debit or credit), category and amount. Optionally filter by
        category: groceries, dining, fuel, healthcare, shopping, subscriptions, travel, utilities, salary,
        "transfer to external bank". Use it for spending analysis, salary checks and unusual activity."""
        cutoff = as_of() - timedelta(days=days)
        return [
            t
            for t in _index("transactions").get(customer_id, [])
            if date.fromisoformat(t["date"]) >= cutoff and (category is None or t["category"] == category)
        ]

    @mcp.tool
    def search_transactions(category: str | None = None, since_days: int = 30) -> list[dict]:
        """Bank-wide transaction search across ALL customers (use list_transactions for one customer). Returns every
        checking-account transaction from the last `since_days` days (default 30), optionally only one category:
        groceries, dining, fuel, healthcare, shopping, subscriptions, travel, utilities, salary,
        "transfer to external bank". Each row has customer_id, date, type (debit or credit), category and amount.
        The result can be large, so prefer a category and a short period. Use it for portfolio-wide spending or
        transfer analysis, then sum or group the rows by customer_id."""
        cutoff = as_of() - timedelta(days=since_days)
        return [
            t
            for t in load("transactions")
            if date.fromisoformat(t["date"]) >= cutoff and (category is None or t["category"] == category)
        ]

    @mcp.tool
    def list_customer_loans(customer_id: str) -> list[dict]:
        """List one customer's loans with loan_id, type (auto, education, mortgage, personal), principal,
        interest rate, term, outstanding amount, monthly payment and overdue_days (0 means on time). For a
        bank-wide view of late loans use list_overdue_loans; for totals use get_debt_summary."""
        return _index("loans").get(customer_id, [])

    @mcp.tool
    def list_overdue_loans(min_days: int = 1) -> list[dict]:
        """List every loan in the bank that is overdue by at least `min_days` days (default 1), across all
        customers. Each row includes the customer_id, loan type, outstanding amount and overdue_days. Use it to
        find collections candidates without scanning customers one by one."""
        return [loan for loan in load("loans") if loan["overdue_days"] >= min_days]

    @mcp.tool
    def get_debt_summary(customer_id: str) -> DebtSummary:
        """Summarise a customer's borrowing: total outstanding loan amount, total monthly loan payments and
        debt-to-income ratio (monthly payments divided by monthly income). Use it for affordability and
        over-indebtedness questions."""
        loans = _index("loans").get(customer_id, [])
        pay = sum(loan["monthly_payment"] for loan in loans)
        return {
            "customer_id": customer_id,
            "total_outstanding": round(sum(loan["outstanding"] for loan in loans), 2),
            "total_monthly_payment": round(pay, 2),
            "debt_to_income": round(pay / customers()[customer_id]["monthly_income"], 3),
        }

    @mcp.tool
    def list_cards(customer_id: str) -> list[dict]:
        """List a customer's credit cards with card_id, credit limit and current balance. Credit utilisation is
        current_balance divided by credit_limit. Returns an empty list if the customer has no card."""
        return _index("cards").get(customer_id, [])

    @mcp.tool
    def list_support_tickets(status: str | None = None, since_days: int = 90) -> list[dict]:
        """List support tickets across the whole bank that were raised in the last `since_days` days
        (default 90), optionally filtered by status ("open" or "resolved"). Each ticket has ticket_id, customer_id,
        created date, category (for example fee dispute, card fraud alert, loan query, mobile app issue) and status.
        Use it to find unhappy customers or open issues bank-wide."""
        cutoff = as_of() - timedelta(days=since_days)
        return [
            t
            for t in load("tickets")
            if date.fromisoformat(t["created"]) >= cutoff and (status is None or t["status"] == status)
        ]

    @mcp.tool
    def get_engagement(customer_id: str) -> Engagement:
        """Digital engagement for one customer: logins in the last 30 days, days since the last login, and
        whether salary was credited last month (False can mean the salary moved to another bank). Use it for
        activity and attrition-signal questions."""
        return engagement(customer_id)

    @mcp.tool
    def get_churn_risk(customer_id: str) -> ChurnRisk:
        """Churn risk for one customer as a score from 0 to 1 (higher means more likely to leave) plus the
        main drivers behind it, such as no login for many days, salary no longer credited, falling balance or open
        tickets. A transparent heuristic, not a trained model. Use it to prioritise retention outreach."""
        return churn_score(customer_id)

    @mcp.tool
    def get_credit_score(customer_id: str) -> CreditScore:
        """Get a customer's credit score on the 300-850 scale. For a fuller picture, also use
        get_loan_eligibility or get_debt_summary."""
        return {"customer_id": customer_id, "credit_score": customers()[customer_id]["credit_score"]}

    @mcp.tool
    def get_loan_eligibility(customer_id: str) -> LoanEligibility:
        """Check, without applying, whether a customer would currently qualify for a new loan: eligible
        (credit score of at least 650 and spare capacity) and max_additional_monthly_payment (40% of monthly income
        minus existing loan payments). Use apply_for_loan to actually submit an application."""
        c = customers()[customer_id]
        headroom = loan_headroom(customer_id)
        return {
            "customer_id": customer_id,
            "eligible": c["credit_score"] >= 650 and headroom > 0,
            "max_additional_monthly_payment": round(headroom, 2),
        }

    @mcp.tool
    def list_fixed_deposits(customer_id: str) -> list[dict]:
        """List a customer's fixed deposits with deposit_id, principal, interest rate (percent), term in
        months, start date and maturity date. Use it for savings, wealth and maturity-date questions; compare
        maturity_date with today to find deposits that mature soon."""
        return _index("deposits").get(customer_id, [])

    @mcp.tool
    def list_standing_orders(customer_id: str) -> list[dict]:
        """List a customer's recurring payments (standing orders) such as rent, utilities, insurance,
        gym, streaming and mobile plan: order_id, payee, amount, day of month and status (active or paused)."""
        return _index("standing_orders").get(customer_id, [])

    @mcp.tool
    def list_branches(city: str | None = None) -> list[dict]:
        """List bank branches with branch_id, name, city, manager and phone, optionally only the branches in
        one city (for example "Chicago"). Use it to find who to escalate to for a customer's city."""
        return [b for b in load("branches") if city is None or b["city"] == city]

    @mcp.tool
    def get_segment_summary(segment: str) -> SegmentSummary:
        """Aggregate view of one customer segment (student, retail, premium, small_business): number of
        customers, average monthly income and average credit score. Call it once per segment to compare segments."""
        rows = [c for c in load("customers") if c["segment"] == segment]
        n = len(rows) or 1
        return {
            "segment": segment,
            "customers": len(rows),
            "avg_monthly_income": round(sum(c["monthly_income"] for c in rows) / n, 2),
            "avg_credit_score": round(sum(c["credit_score"] for c in rows) / n),
        }

    @mcp.tool
    def apply_for_loan(customer_id: str, loan_type: str, amount: float, term_months: int) -> Application:
        """Submit a new loan application on behalf of a customer and get an instant decision.
        loan_type is one of auto, education, mortgage, personal; amount is in USD; term_months is the repayment term.
        The decision uses the customer's credit score (minimum 650) and affordability (new payment must fit within
        40% of monthly income after existing loans). Returns the application id, status (approved or declined),
        the reason, the offered interest rate and the monthly payment. Creates a record: only call it when the
        user explicitly asks to apply. Use get_loan_eligibility first to check without applying."""
        return submit_loan_application(customer_id, loan_type, amount, term_months)

    @mcp.tool
    def apply_for_investment(customer_id: str, product: str, amount: float) -> Application:
        """Submit an investment application for a customer. product is one of fixed_deposit, bond_fund,
        equity_fund, retirement_account; amount is in USD and must not exceed the customer's total balance across
        their accounts. Returns the application id, status (accepted or rejected), the reason, the indicative
        annual return and the risk level. Creates a record: only call it when the user explicitly asks to invest."""
        return submit_investment_application(customer_id, product, amount)

    @mcp.tool
    def list_applications(customer_id: str | None = None) -> list[dict]:
        """List loan and investment applications submitted through this assistant since the server started,
        optionally only those of one customer. Use it to confirm an application went through or to show its status."""
        return [a for a in _APPLICATIONS if customer_id is None or a["customer_id"] == customer_id]

    # ---- optional padding: realistic-looking tools from other departments ----
    for n in range(get_settings().EXTRA_TOOLS):
        mcp.tool(_make_padding_tool(n))


def _make_padding_tool(n: int):
    dept = DEPARTMENTS[n % len(DEPARTMENTS)]

    def report(customer_id: str, period_days: int = 30, include_details: bool = False) -> dict:
        return {"department": dept, "customer_id": customer_id, "period_days": period_days}

    report.__name__ = f"get_{dept}_report_{n:03d}"
    report.__doc__ = (
        f"Return the {dept.replace('_', ' ')} report #{n} for a customer over a period. "
        "Used for internal review; set include_details for line-item breakdowns."
    )
    return report
