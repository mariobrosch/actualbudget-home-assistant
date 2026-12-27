"""Regression tests for the write-action input and retry semantics."""

from datetime import date
from decimal import Decimal
import unittest

from actual.queries import create_account, get_budget, get_or_create_category, get_transactions
from homeassistant.exceptions import ServiceValidationError
from sqlmodel import Session, SQLModel, create_engine
import voluptuous as vol

from custom_components.actualbudget import actions
from custom_components.actualbudget.writes import monetary_amount, write_budget, write_transactions


class WriteActionTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        self.session = self.enterContext(Session(engine))
        create_account(self.session, "Checking")
        get_or_create_category(self.session, "Groceries")
        self.session.commit()

    def test_exact_import_id_skips_existing_transaction(self):
        transaction = actions.TRANSACTION({
            "account": "Checking", "date": "2026-12-27", "amount": "-12.34",
            "category": "Groceries", "imported_id": "test-key",
        })
        result = write_transactions(self.session, [transaction])
        retry = write_transactions(self.session, [{**transaction, "amount": Decimal("-99")}])
        self.assertEqual(retry["transaction_ids"], result["transaction_ids"])
        self.assertEqual(retry["skipped"], 1)
        self.assertEqual(get_transactions(self.session)[0].amount, -1234)

    def test_same_amount_without_import_id_is_a_distinct_transaction(self):
        transaction = actions.TRANSACTION({
            "account": "Checking", "date": "2026-12-27", "amount": "-12.34",
        })
        result = write_transactions(self.session, [transaction, transaction])
        self.assertEqual(result["created"], 2)
        self.assertEqual(len(set(result["transaction_ids"])), 2)

    def test_missing_category_is_rejected_without_creating_a_category(self):
        transaction = actions.TRANSACTION({
            "account": "Checking", "date": "2026-12-27", "amount": "-12.34",
            "category": "Unknown",
        })
        with self.assertRaises(ServiceValidationError):
            write_transactions(self.session, [transaction])
        self.assertEqual(get_transactions(self.session), [])

    def test_setting_budget_preserves_carryover(self):
        month = date(2026, 12, 1)
        write_budget(self.session, "Groceries", Decimal("80.00"), [month])
        get_budget(self.session, month, "Groceries").carryover = 1
        self.session.commit()
        write_budget(self.session, "Groceries", Decimal("85.19"), [month])
        result = get_budget(self.session, month, "Groceries")
        self.assertEqual((result.amount, result.carryover), (8519, 1))

    def test_rejects_nonfinite_amounts_and_invalid_months(self):
        for value in ("NaN", "Inf", "1.001", "1e10000000", True):
            with self.subTest(value=value), self.assertRaises(vol.Invalid):
                monetary_amount(value)
        for months in (["2026-1"], ["2026-13"], ["2026-12", "2026-12"]):
            with self.subTest(months=months), self.assertRaises(vol.Invalid):
                actions.SET_BUDGET({
                    "config_entry_id": "test", "category": "Groceries",
                    "months": months, "amount": "10",
                })
