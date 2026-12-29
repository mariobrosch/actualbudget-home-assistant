"""Read-only dashboard projections from the local Actual snapshot."""

from collections import Counter
from datetime import date, timedelta
import json

from actual.schedules import Schedule
from actual.utils.conversions import cents_to_decimal, date_to_int, int_to_date, next_month
from sqlalchemy import text


def money(cents):
    return float(cents_to_decimal(cents))


# Require reciprocal links and opposite amounts, never just matching labels or dates.
TRANSFER_JOIN = """
    LEFT JOIN transactions peer ON peer.id = t.transferred_id
        AND peer.transferred_id = t.id AND peer.acct != t.acct
        AND peer.amount = -t.amount AND t.amount != 0
        AND COALESCE(peer.tombstone, 0) = 0 AND peer.date IS NOT NULL
        AND COALESCE(peer.isChild, 0) = 0 AND COALESCE(t.isChild, 0) = 0
        AND COALESCE(peer.isParent, 0) = 0 AND COALESCE(t.isParent, 0) = 0
        AND COALESCE(peer.starting_balance_flag, 0) = 0
        AND COALESCE(t.starting_balance_flag, 0) = 0
    LEFT JOIN accounts other ON other.id = peer.acct
        AND other.tombstone = 0 AND other.offbudget = 0
"""


def recent(session, today):
    """Build both five-row views, keeping the latest side of each visible pair."""
    rows = session.execute(text(f"""
        SELECT t.id, t.acct, t.financial_id, t.transferred_id,
               t.date, t.amount, a.name AS account, p.name AS payee,
               peer.acct AS peer_account, peer.date AS peer_date,
               peer.financial_id AS peer_import_id, peer_payee.name AS peer_name,
               CASE WHEN t.isParent = 1 THEN 'Split' ELSE c.name END AS category,
               CASE WHEN other.closed = 0 AND peer.date <= :today THEN other.name END AS partner,
               peer.id AS peer_id
        FROM transactions t JOIN accounts a ON a.id = t.acct
        {TRANSFER_JOIN}
        LEFT JOIN payees peer_payee ON peer_payee.id = peer.description
        LEFT JOIN payees p ON p.id = t.description
        LEFT JOIN category_mapping m ON m.id = t.category
        LEFT JOIN categories c ON c.id = COALESCE(m.transferId, t.category)
        WHERE t.date <= :today AND COALESCE(t.tombstone,0)=0
          AND a.tombstone=0 AND a.offbudget=0 AND a.closed=0
          AND COALESCE(t.isChild,0)=0 AND COALESCE(t.starting_balance_flag,0)=0
          AND t.amount IS NOT NULL
        ORDER BY t.date DESC, t.sort_order DESC, t.id DESC
    """), {"today": date_to_int(today)})
    latest, external = [], []
    paired = set()
    seen = {}

    def check(item, account, day, cents, payee, import_id):
        keys = [("details", account, day, cents, (payee or "").strip().casefold())]
        if import_id:
            keys.append(("import", account, import_id))
        for key in keys:
            previous = seen.setdefault(key, item)
            if previous is not item:
                previous["possible_duplicate"] = item["possible_duplicate"] = True

    for r in rows:
        if r.id in paired:
            continue
        item = dict(transaction_id=r.id, imported_id=r.financial_id,
                    transferred_id=r.transferred_id, possible_duplicate=False,
                    date=int_to_date(r.date).isoformat(), amount=money(r.amount),
                    account=r.account, label=r.payee or r.account, category=r.category)
        if r.partner is not None:
            if len(latest) == 5:
                continue
            paired.add(r.peer_id)
            check(item, r.peer_account, r.peer_date, -r.amount, r.peer_name, r.peer_import_id)
            source, target = (r.account, r.partner) if r.amount < 0 else (r.partner, r.account)
            item.update(transfer=True, label=f"{source} → {target}", category=None)
        else:
            external.append(item)
        check(item, r.acct, r.date, r.amount, r.payee, r.financial_id)
        if len(latest) < 5:
            latest.append(item)
        if len(external) == 5:
            break
    rows.close()
    return {"recent_transactions": latest, "without_transfers": external}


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
        "recent_transactions": (None, recent(session, today)),
        "upcoming_payments": (None, {"payments": planned}),
    }
