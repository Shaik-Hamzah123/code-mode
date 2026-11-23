"""Generate the synthetic bank dataset: one JSON file per resource in data/.

Every customer gets a hidden "attrition propensity" that drives (with noise) falling balances,
support complaints, fewer logins, salary moving elsewhere and late loan payments, so the signals
correlate the way they do in real data. The hidden value is never written to disk.

Fully deterministic (seeded):

    uv run python -m scripts.generate_data
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
AS_OF = date(2026, 11, 23)
N_CUSTOMERS = 300
SEED = 7

FIRST = [
    "Olivia",
    "Liam",
    "Emma",
    "Noah",
    "Ava",
    "Elijah",
    "Sophia",
    "Mateo",
    "Isabella",
    "Lucas",
    "Mia",
    "Amir",
    "Harper",
    "Ethan",
    "Priya",
    "Daniel",
    "Chloe",
    "Arjun",
    "Grace",
    "Omar",
    "Zoe",
    "Wei",
    "Hannah",
    "Diego",
    "Nora",
    "Kenji",
    "Layla",
    "Samuel",
    "Ivy",
    "Tariq",
]
LAST = [
    "Johnson",
    "Garcia",
    "Chen",
    "Patel",
    "Smith",
    "Nguyen",
    "Kim",
    "Rossi",
    "Brown",
    "Khan",
    "Lopez",
    "Murphy",
    "Silva",
    "Cohen",
    "Ahmed",
    "Taylor",
    "Novak",
    "Okafor",
    "Davies",
    "Sato",
]
CITIES = ["Austin", "Denver", "Seattle", "Chicago", "Atlanta", "Boston", "Phoenix", "Portland", "Miami", "Columbus"]
TICKET_CATEGORIES = [
    "fee dispute",
    "card fraud alert",
    "loan query",
    "mobile app issue",
    "branch service",
    "interest rate complaint",
    "account closure enquiry",
]
MERCHANTS = {
    "groceries": (20, 160),
    "dining": (12, 90),
    "utilities": (45, 220),
    "fuel": (25, 85),
    "subscriptions": (8, 30),
    "shopping": (25, 300),
    "travel": (80, 900),
    "healthcare": (30, 400),
}


def month_start(back: int) -> date:
    y, m = AS_OF.year, AS_OF.month - back
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def build_extras(customers: list[dict]) -> tuple[list, list, list]:
    """Fixed deposits, standing orders and branches.

    Uses its own RNG so adding or changing these never shifts the core dataset (and so the ground truth,
    the 44-call count and the numbers quoted in the README).
    """
    rng = random.Random(SEED + 1)
    cities = sorted({c["city"] for c in customers})
    branches = [
        {
            "branch_id": f"B{i:02d}",
            "city": city,
            "name": f"Northwind {city} {suffix}",
            "manager": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            "phone": f"555-01{rng.randint(10, 99)}",
        }
        for i, city in enumerate(cities, 1)
        for suffix in (["Central", "Riverside"] if i % 2 else ["Central"])
    ]
    deposits, standing_orders = [], []
    for c in customers:
        cid = c["customer_id"]
        if rng.random() < {"premium": 0.6, "small_business": 0.4, "retail": 0.25, "student": 0.05}[c["segment"]]:
            principal = round(rng.uniform(2, 12) * c["monthly_income"], -2)
            term = rng.choice([6, 12, 24, 36])
            start = AS_OF - timedelta(days=rng.randint(10, 700))
            deposits.append(
                {
                    "deposit_id": f"D{len(deposits) + 1:05d}",
                    "customer_id": cid,
                    "principal": principal,
                    "rate_pct": round(rng.uniform(3.2, 5.4), 2),
                    "term_months": term,
                    "start_date": str(start),
                    "maturity_date": str(start + timedelta(days=30 * term)),
                }
            )
        for payee in rng.sample(
            ["Landlord", "Utilities", "Insurance", "Gym", "Streaming", "Mobile plan"], rng.choice([0, 1, 2, 3])
        ):
            standing_orders.append(
                {
                    "order_id": f"S{len(standing_orders) + 1:05d}",
                    "customer_id": cid,
                    "payee": payee,
                    "amount": round(rng.uniform(15, 1800 if payee == "Landlord" else 220), 2),
                    "day_of_month": rng.randint(1, 28),
                    "status": rng.choices(["active", "paused"], [0.9, 0.1])[0],
                }
            )
    return deposits, standing_orders, branches


def build() -> dict[str, list | dict]:
    rng = random.Random(SEED)
    customers, engagement, accounts, loans, cards, tickets, transactions = [], [], [], [], [], [], []

    for i in range(1, N_CUSTOMERS + 1):
        cid = f"C{i:04d}"
        # hidden driver; ~20% of customers are genuinely drifting away
        propensity = min(1.0, max(0.0, rng.betavariate(1.2, 3.2)))
        age = rng.randint(19, 72)
        segment = rng.choices(["student", "retail", "premium", "small_business"], [0.1, 0.55, 0.2, 0.15])[0]
        income = {
            "student": (900, 2200),
            "retail": (2800, 7500),
            "premium": (8000, 22000),
            "small_business": (4000, 18000),
        }[segment]
        monthly_income = round(rng.uniform(*income), 2)
        credit = int(max(480, min(840, 560 + monthly_income / 90 + rng.gauss(0, 55) - propensity * 45)))
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        salary_moved = rng.random() < (0.05 + 0.7 * propensity)

        city = rng.choice(CITIES)
        joined = str(AS_OF - timedelta(days=rng.randint(60, 4500)))
        logins = max(0, int(rng.gauss(22 * (1 - propensity) + 2, 5)))
        days_since = max(0, int(rng.gauss(2 + 40 * propensity**1.5, 4)))

        customers.append(
            {
                "customer_id": cid,
                "name": name,
                "email": f"{name.lower().replace(' ', '.')}{i}@example.com",
                "age": age,
                "city": city,
                "segment": segment,
                "joined": joined,
                "monthly_income": monthly_income,
                "credit_score": credit,
            }
        )
        engagement.append(
            {
                "customer_id": cid,
                "logins_last_30d": logins,
                "days_since_last_login": days_since,
                "salary_credited_last_month": not salary_moved,
            }
        )

        # accounts + 6 months of month-end balances
        for kind in ["checking"] + (["savings"] if rng.random() < 0.6 else []):
            base = monthly_income * (rng.uniform(0.6, 2.5) if kind == "checking" else rng.uniform(2, 9))
            drift = -0.30 * propensity + rng.gauss(0.01, 0.025)
            series, bal = [], base
            for back in range(5, -1, -1):
                bal = max(50.0, bal * (1 + drift + rng.gauss(0, 0.03)))
                series.append({"month": month_start(back).strftime("%Y-%m"), "balance": round(bal, 2)})
            accounts.append(
                {
                    "account_id": f"A{len(accounts) + 1:05d}",
                    "customer_id": cid,
                    "type": kind,
                    "balance": series[-1]["balance"],
                    "balance_history": series,
                }
            )

        # checking-account transactions, last 90 days
        for _ in range(rng.randint(18, 34)):
            d = AS_OF - timedelta(days=rng.randint(0, 89))
            cat = rng.choice(list(MERCHANTS))
            lo, hi = MERCHANTS[cat]
            transactions.append(
                {
                    "customer_id": cid,
                    "date": str(d),
                    "type": "debit",
                    "category": cat,
                    "amount": round(rng.uniform(lo, hi), 2),
                }
            )
        for back in range(3):
            if back > 0 or not salary_moved:
                transactions.append(
                    {
                        "customer_id": cid,
                        "date": str(month_start(back) + timedelta(days=1)),
                        "type": "credit",
                        "category": "salary",
                        "amount": monthly_income,
                    }
                )
        if rng.random() < 0.05 + 0.5 * propensity:
            transactions.append(
                {
                    "customer_id": cid,
                    "date": str(AS_OF - timedelta(days=rng.randint(3, 40))),
                    "type": "debit",
                    "category": "transfer to external bank",
                    "amount": round(monthly_income * rng.uniform(1.0, 3.5), 2),
                }
            )

        # loans: late payments correlate with low credit and high propensity
        if rng.random() < 0.55:
            for _ in range(rng.choices([1, 2, 3], [0.6, 0.3, 0.1])[0]):
                ltype = rng.choice(["mortgage", "auto", "personal", "education"])
                principal = round(
                    {
                        "mortgage": rng.uniform(120000, 520000),
                        "auto": rng.uniform(9000, 55000),
                        "personal": rng.uniform(2000, 30000),
                        "education": rng.uniform(8000, 70000),
                    }[ltype],
                    2,
                )
                rate = round(rng.uniform(3.2, 9.5) + (700 - credit) / 120, 2)
                term = {"mortgage": 360, "auto": 60, "personal": 36, "education": 120}[ltype]
                r = rate / 1200
                payment = round(principal * r / (1 - (1 + r) ** -term), 2)
                risk = propensity * 0.5 + max(0, (650 - credit) / 300)
                overdue = rng.choices(
                    [0, 15, 30, 60, 90],
                    [max(0.05, 0.9 - risk), 0.06, 0.05 + risk * 0.1, 0.03 + risk * 0.1, 0.02 + risk * 0.08],
                )[0]
                loans.append(
                    {
                        "loan_id": f"L{len(loans) + 1:05d}",
                        "customer_id": cid,
                        "type": ltype,
                        "principal": principal,
                        "interest_rate_pct": rate,
                        "term_months": term,
                        "outstanding": round(principal * rng.uniform(0.25, 0.97), 2),
                        "monthly_payment": payment,
                        "overdue_days": overdue,
                        "status": "active",
                    }
                )

        # credit card
        if rng.random() < 0.7:
            limit = round(max(500, monthly_income * rng.uniform(0.8, 3.5)), -2)
            cards.append(
                {
                    "card_id": f"K{len(cards) + 1:05d}",
                    "customer_id": cid,
                    "credit_limit": limit,
                    "current_balance": round(limit * min(0.98, rng.uniform(0.05, 0.5) + propensity * 0.3), 2),
                }
            )

        # support tickets: unhappy customers complain more, and resolve less
        n_tickets = rng.choices(
            [0, 1, 2, 3], [0.62 - 0.35 * propensity, 0.20, 0.12 + 0.1 * propensity, 0.05 + 0.2 * propensity]
        )[0]
        for _ in range(n_tickets):
            created = AS_OF - timedelta(days=rng.randint(1, 150))
            recent = (AS_OF - created).days <= 90
            is_open = rng.random() < (0.03 + 0.28 * propensity if recent else 0.05)
            tickets.append(
                {
                    "ticket_id": f"T{len(tickets) + 1:05d}",
                    "customer_id": cid,
                    "created": str(created),
                    "category": rng.choice(TICKET_CATEGORIES),
                    "status": "open" if is_open else "resolved",
                }
            )

    deposits, standing_orders, branches = build_extras(customers)

    return {
        "meta": {"as_of": str(AS_OF), "currency": "USD", "note": "synthetic data"},
        "customers": customers,
        "engagement": engagement,
        "accounts": accounts,
        "transactions": transactions,
        "loans": loans,
        "cards": cards,
        "tickets": tickets,
        "deposits": deposits,
        "standing_orders": standing_orders,
        "branches": branches,
    }


def main() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    for name, payload in build().items():
        path = DATA_DIR / f"{name}.json"
        path.write_text(json.dumps(payload, indent=1))
        n = len(payload) if isinstance(payload, list) else "-"
        print(f"wrote {path.relative_to(DATA_DIR.parent)}  ({path.stat().st_size / 1e3:,.0f} KB, {n} rows)")


if __name__ == "__main__":
    main()
