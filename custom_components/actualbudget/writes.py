"""Validate and apply write actions to an Actual budget session."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import voluptuous as vol

from actual.database import Categories, Transactions
from actual.queries import create_budget, create_transaction, get_account, get_category
from homeassistant.exceptions import ServiceValidationError
from sqlalchemy.exc import MultipleResultsFound
from sqlmodel import Session, select


def monetary_amount(value: object) -> Decimal:
    """Accept an exact amount representable in Actual's integer cents."""
    if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool):
        raise vol.Invalid("enter a monetary amount")
    try:
        amount = Decimal(str(value))
        if (
            not amount.is_finite()
            or amount.copy_abs() > Decimal("90071992547409.91")
            or amount != amount.quantize(Decimal("0.01"))
        ):
            raise vol.Invalid("enter a finite monetary amount with at most two decimals")
    except InvalidOperation as err:
        raise vol.Invalid("enter a valid monetary amount") from err
    return amount


def budget_month(value: str) -> date:
    """Convert a strict YYYY-MM value to the first day of that month."""
    try:
        month = date.fromisoformat(f"{value}-01")
    except ValueError as err:
        raise vol.Invalid("enter a month as YYYY-MM") from err
    if month.isoformat()[:7] != value:
        raise vol.Invalid("enter a month as YYYY-MM")
    return month


def _find_category(session: Session, value: str) -> Categories:
    try:
        category = session.get(Categories, value) or get_category(session, value)
    except MultipleResultsFound as err:
        raise ServiceValidationError("Category name is ambiguous. Use its ID.") from err
    if category is None or category.tombstone:
        raise ServiceValidationError("Category not found. Use an existing name or ID.")
    return category


def write_transactions(session: Session, transactions: list[dict]) -> dict:
    """Create transactions and skip retries with an exact import ID."""
    ids: list[str] = []
    created = 0
    for transaction in transactions:
        try:
            account = get_account(session, transaction["account"])
        except MultipleResultsFound as err:
            raise ServiceValidationError("Account name is ambiguous. Use its ID.") from err
        if account is None or account.closed:
            raise ServiceValidationError("Account not found or closed. Use an open account.")

        imported_id = transaction.get("imported_id")
        if imported_id:
            try:
                existing = session.exec(
                    select(Transactions).where(
                        Transactions.acct == account.id,
                        Transactions.financial_id == imported_id,
                        Transactions.tombstone == 0,
                    )
                ).one_or_none()
            except MultipleResultsFound as err:
                raise ServiceValidationError(
                    "Multiple transactions already use that import ID on this account."
                ) from err
            if existing is not None:
                ids.append(existing.id)
                continue

        category = transaction.get("category")
        result = create_transaction(
            session,
            date=transaction["date"],
            account=account,
            amount=transaction["amount"],
            category=_find_category(session, category) if category else None,
            payee=transaction.get("payee") or None,
            notes=transaction.get("notes", ""),
            imported_id=imported_id,
            cleared=transaction.get("cleared", False),
        )
        ids.append(result.id)
        created += 1
    return {"transaction_ids": ids, "created": created, "skipped": len(ids) - created}


def write_budget(
    session: Session, category: str, amount: Decimal, months: list[date]
) -> dict:
    """Replace the allocation for each specified month, preserving carryover."""
    target = _find_category(session, category)
    for month in months:
        create_budget(session, month, target, amount)
    return {"months": [month.isoformat()[:7] for month in months]}
