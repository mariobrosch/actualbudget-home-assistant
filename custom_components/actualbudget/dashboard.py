"""Read-only dashboard projections from the local Actual snapshot."""

from collections import Counter
from datetime import date, timedelta
import json

from actual.schedules import Schedule
from actual.utils.conversions import cents_to_decimal, date_to_int, int_to_date, next_month
from sqlalchemy import text


def money(cents):
    return float(cents_to_decimal(cents))


def recent(session, today):
    rows = session.execute(text("""
        SELECT t.date, t.amount, a.name AS account, p.name AS payee,
               CASE WHEN t.isParent = 1 THEN 'Split' ELSE c.name END AS category
        FROM transactions t JOIN accounts a ON a.id = t.acct
        LEFT JOIN payees p ON p.id = t.description
        LEFT JOIN category_mapping m ON m.id = t.category
        LEFT JOIN categories c ON c.id = COALESCE(m.transferId, t.category)
        WHERE t.date <= :today AND COALESCE(t.tombstone,0)=0
          AND a.tombstone=0 AND a.offbudget=0 AND a.closed=0
          AND COALESCE(t.isChild,0)=0 AND COALESCE(t.starting_balance_flag,0)=0
          AND t.amount IS NOT NULL
        ORDER BY t.date DESC, t.sort_order DESC, t.id DESC LIMIT 5
    """), {"today": date_to_int(today)})
    return [dict(date=int_to_date(r.date).isoformat(), amount=money(r.amount),
                 account=r.account, label=r.payee or r.account, category=r.category)
            for r in rows]


def upcoming(session, today):
    """Expand fixed amounts and suppress occurrences already in the register."""
    end = today + timedelta(days=31)
    posted = Counter(session.execute(text("""
        SELECT schedule, date FROM transactions WHERE schedule IS NOT NULL
        AND COALESCE(tombstone,0)=0 AND COALESCE(isChild,0)=0
        AND date BETWEEN :start AND :end
    """), {"start": date_to_int(today), "end": date_to_int(end)}).all())
    accounts = dict(session.execute(text("""
        SELECT id, name FROM accounts WHERE tombstone=0 AND offbudget=0 AND closed=0
    """)).all())
    payees = {p.id: p for p in session.execute(text("SELECT id,name,transfer_acct FROM payees"))}
    result = []
    for row in session.execute(text("""
        SELECT s.id,s.name,r.conditions FROM schedules s JOIN rules r ON r.id=s.rule
        WHERE COALESCE(s.tombstone,0)=0 AND COALESCE(s.completed,0)=0
          AND COALESCE(r.tombstone,0)=0
    """)):
        try:
            conditions = {c["field"]: c for c in json.loads(row.conditions)}
            value = conditions["date"]["value"]
            amount = conditions["amount"]
            account = conditions["acct"]["value"]
            payee = payees.get(conditions.get("description", {}).get("value"))
            if (account not in accounts or (payee and payee.transfer_acct in accounts)
                    or amount["op"] != "is" or not isinstance(amount["value"], int)):
                continue
            dates = (Schedule.model_validate(value).xafter(today, 32)
                     if isinstance(value, dict) else [date.fromisoformat(value)])
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError, IndexError):
            continue
        for day in dates:
            if not today <= day < end:
                continue
            key = (row.id, date_to_int(day))
            if posted[key]:
                posted[key] -= 1
                continue
            result.append(dict(date=day.isoformat(), amount=money(amount["value"]),
                               label=row.name or (payee and payee.name) or accounts[account],
                               account=accounts[account]))
    return sorted(result, key=lambda item: item["date"])


def overview(session, today, data, budget, expenses, previous, spending_query, visible):
    first = today.replace(day=1)
    end = next_month(first)
    daily = Counter()
    for row in session.execute(spending_query, {"start": date_to_int(first), "end": date_to_int(end)}):
        if row.category in visible:
            daily[row.month] -= row.amount or 0
    days = {day.isoformat(): money(daily[date_to_int(day)])
            for day in (first + timedelta(days=i) for i in range((end-first).days))}
    total = sum(a.balance for a in data.accounts.values() if not a.closed and not a.off_budget)
    planned = upcoming(session, today)
    forecast = round(float(total) + sum(p["amount"] for p in planned if p["date"] < end.isoformat()), 2)
    return {
        "total_balance": (float(total), {}),
        "monthly_budget": (money(budget), {}),
        "monthly_spending": (money(expenses), {"daily": days, "previous_month": money(previous),
                                               "change": money(expenses - previous)}),
        "monthly_remaining": (money(budget-expenses), {}),
        "month_end_balance": (forecast, {}),
        "recent_transactions": (None, {"recent_transactions": recent(session, today)}),
        "upcoming_payments": (None, {"payments": planned}),
    }
