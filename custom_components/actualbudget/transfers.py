"""Protect existing transfers and identify orphaned copies for manual review."""

import json
from hashlib import sha256

from actual.database import Transactions
from actual.queries import get_ruleset
from actual.utils.conversions import int_to_date
from sqlalchemy import event, inspect, text


def _keep_transfer_payees(session, flush_context, instances):
    # Reconciliation overwrites the payee even on an already linked transfer.
    # Restore it before actualpy serializes the change into its sync messages.
    for row in session.dirty:
        if isinstance(row, Transactions) and row.transferred_id:
            history = inspect(row).attrs.payee_id.history
            if history.deleted:
                row.payee_id = history.deleted[0]


def sync_bank(actual):
    """Run rules once per unlinked import, preserving existing transfer pairs."""
    session = actual.session
    event.listen(session, "before_flush", _keep_transfer_payees, insert=True)
    try:
        imported = actual.run_bank_sync(run_rules=False)
        session.flush()
    finally:
        event.remove(session, "before_flush", _keep_transfer_payees)
    pending = {row.id: row for row in imported if not row.transferred_id}
    if not pending:
        return
    rules = get_ruleset(session)
    targets = dict(session.execute(text(
        "SELECT id, transfer_acct FROM payees WHERE transfer_acct IS NOT NULL"
    )).all())
    # Preserve actualpy's stage order. Skip a transfer rule as a unit when the
    # destination already has a possible counterpart. Never infer a link by amount.
    for stage in ("pre", None, "post"):
        for rule in rules:
            if rule.stage != stage:
                continue
            destinations = [
                targets[a.value] for a in rule.actions
                if a.field == "description" and isinstance(a.value, str) and a.value in targets
            ]
            for row in pending.values():
                if destinations:
                    if row.transferred_id or not rule.evaluate(row):
                        continue
                    session.flush()
                    if any(_has_counterpart(session, row, acct) for acct in destinations):
                        continue
                rule.run(row)


def _has_counterpart(session, row, account):
    return session.scalar(text("""
        SELECT 1 FROM transactions
        WHERE acct=:account AND date=:day AND amount=:opposite
          AND COALESCE(tombstone,0)=0 AND COALESCE(isChild,0)=0
          AND COALESCE(starting_balance_flag,0)=0 LIMIT 1
    """), {"account": account, "day": row.date, "opposite": -row.amount})


_ORPHANS = text("""
    SELECT t.id, t.date, t.amount, a.name AS account, t.transferred_id AS peer_id,
           p.transferred_id AS kept_id, t.financial_id,
           CASE WHEN k.id IS NOT NULL AND k.transferred_id = p.id
             AND k.id != t.id AND p.acct != t.acct AND k.acct = t.acct
             AND t.amount != 0 AND t.amount = k.amount AND p.amount = -t.amount
             AND t.date = k.date AND p.date = t.date
             AND t.financial_id IS NULL AND t.category IS NULL
             AND COALESCE(t.reconciled,0) = 0 AND COALESCE(t.pending,0) = 0
             AND t.schedule IS NULL AND t.parent_id IS NULL
             AND t.description = k.description AND pay.transfer_acct = p.acct
             AND (COALESCE(t.notes,'') = '' OR t.notes IS k.notes)
             AND COALESCE(t.isChild,0) + COALESCE(p.isChild,0) + COALESCE(k.isChild,0) = 0
             AND COALESCE(t.isParent,0) + COALESCE(p.isParent,0) + COALESCE(k.isParent,0) = 0
             AND COALESCE(t.starting_balance_flag,0) = 0
             AND a.tombstone = 0 AND b.tombstone = 0
             AND NOT EXISTS (SELECT 1 FROM transactions x WHERE x.transferred_id=t.id
                             AND COALESCE(x.tombstone,0)=0)
           THEN 1 ELSE 0 END AS eligible
    FROM transactions t
    LEFT JOIN transactions p ON p.id=t.transferred_id AND COALESCE(p.tombstone,0)=0
    LEFT JOIN transactions k ON k.id=p.transferred_id AND COALESCE(k.tombstone,0)=0
    LEFT JOIN accounts a ON a.id=t.acct
    LEFT JOIN accounts b ON b.id=p.acct
    LEFT JOIN payees pay ON pay.id=t.description
    WHERE COALESCE(t.tombstone,0)=0 AND t.transferred_id IS NOT NULL
      AND p.transferred_id IS NOT t.id
    ORDER BY t.date DESC, t.id
""")


def check_transfers(session):
    """List broken links across the entire budget, including ineligible rows."""
    findings = []
    for row in session.execute(_ORPHANS):
        item = {
            "transaction_id": row.id, "account": row.account,
            "date": int_to_date(row.date).isoformat() if row.date else None,
            "amount": row.amount / 100 if row.amount is not None else None,
            "transferred_id": row.peer_id, "kept_id": row.kept_id,
            "has_import_id": bool(row.financial_id), "repairable": bool(row.eligible),
        }
        if row.eligible:
            item["balance_change"] = -item["amount"]
            item["confirmation"] = sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:20]
        findings.append(item)
    return {"count": len(findings), "findings": findings}


class UnsafeRepair(ValueError):
    """The selected entry no longer qualifies for repair."""


def repair_transfer(session, transaction_id, confirmation):
    """Recheck a specific preview and tombstone only its unreferenced copy."""
    for item in check_transfers(session)["findings"]:
        if (item["transaction_id"] == transaction_id and item["repairable"]
                and item["confirmation"] == confirmation):
            session.get(Transactions, transaction_id).delete()
            return {"removed": transaction_id, "kept": item["kept_id"],
                    "balance_change": item["balance_change"]}
    raise UnsafeRepair("No matching safe repair. Run check_duplicate_transfers again.")
