"""Regression cases for actualpy's transfer payee replacement on repeated imports."""

import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from actual import Actual
from actual.database import Transactions, strong_reference_session
from actual.queries import create_account, create_rule, create_transfer
from actual.rules import Action, Condition, Rule
from sqlmodel import Session, SQLModel, create_engine, select

from custom_components.actualbudget.transfers import (
    UnsafeRepair,
    check_transfers,
    repair_transfer,
    sync_bank,
)


class TransferTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        self.s = strong_reference_session(Session(engine))
        self.addCleanup(self.s.close)
        self.day = date(2026, 12, 28)
        a = create_account(self.s, "Checking")
        b = create_account(self.s, "Savings")
        self.s.flush()
        for account in (a, b):
            account.account_id = account.name
            account.account_sync_source = "simpleFin"
        self.out, self.credit = create_transfer(self.s, self.day, a, b, 100)
        create_rule(self.s, Rule(
            conditions=[Condition(field="acct", op="is", value=a.id)],
            actions=[Action(field="description", value=b.payee.id)],
        ))
        self.s.commit()
        self.api = Actual.__new__(Actual)
        self.api._session = self.s
        self.api.bank_sync_status = lambda *_: SimpleNamespace(data=SimpleNamespace(configured=True))
        self.api.bank_sync_transactions = self.response
        self.both = False

    def response(self, method, account, *args, **kwargs):
        tx = SimpleNamespace(
            booked=True, payee_name="Bank text", date=self.day, notes="transfer",
            transaction_id="id-" + account,
            transaction_amount=SimpleNamespace(amount=Decimal(-100 if account == "Checking" else 100)),
        )
        rows = [tx] if self.both or account == "Checking" else []
        return SimpleNamespace(data=SimpleNamespace(balance=sum(r.transaction_amount.amount for r in rows), transactions=SimpleNamespace(all=rows)))

    def assert_pair(self):
        live = self.s.exec(select(Transactions).where(Transactions.tombstone == 0)).all()
        self.assertEqual(sorted(t.amount for t in live), [-10000, 10000])
        self.assertEqual(live[0].transferred_id, live[1].id)
        self.assertEqual(live[1].transferred_id, live[0].id)

    def test_repeated_import_preserves_both_sides(self):
        payees = self.out.payee_id, self.credit.payee_id
        for self.both in (False, True, True):
            sync_bank(self.api)
            self.s.commit()
            self.assert_pair()
            self.assertEqual((self.out.payee_id, self.credit.payee_id), payees)
            self.assertEqual(self.out.transferred_id, self.credit.id)
        self.assertEqual(self.credit.financial_id, "id-Savings")

    def test_new_transfer_still_runs_rule_once(self):
        self.out.delete()
        self.credit.delete()
        self.s.commit()
        for _ in range(2):
            sync_bank(self.api)
            self.s.commit()
            self.assert_pair()

    def test_simultaneous_bank_rows_do_not_create_third_entry(self):
        self.both = True
        self.out.delete()
        self.credit.delete()
        self.s.commit()
        for _ in range(2):
            sync_bank(self.api)
            self.s.commit()
            rows = self.s.exec(select(Transactions).where(Transactions.tombstone == 0)).all()
            self.assertEqual(len(rows), 2)
            self.assertEqual({r.financial_id for r in rows}, {"id-Checking", "id-Savings"})
            self.assertTrue(all(not r.transferred_id for r in rows))

    def reproduce(self):
        self.api.run_bank_sync(run_rules=True)
        self.s.commit()
        result = check_transfers(self.s)
        self.assertEqual(result["count"], 1)
        self.assertFalse(self.s.info.get("messages"))
        return result["findings"][0]

    def test_repair_only_orphan(self):
        item = self.reproduce()
        self.assertEqual(item["transaction_id"], self.credit.id)
        self.assertEqual(item["balance_change"], -100)
        with self.assertRaises(UnsafeRepair):
            repair_transfer(self.s, self.credit.id, "bad")
        with self.assertRaises(UnsafeRepair):
            repair_transfer(self.s, item["kept_id"], item["confirmation"])
        repair_transfer(self.s, self.credit.id, item["confirmation"])
        self.s.flush()
        self.assertEqual(len(self.s.info["messages"]), 1)
        self.assertEqual(self.s.info["messages"][0].column, "tombstone")
        self.s.commit()
        self.assert_pair()
        with self.assertRaises(UnsafeRepair):
            repair_transfer(self.s, self.credit.id, item["confirmation"])
        sync_bank(self.api)
        self.s.commit()
        self.assert_pair()

    def test_changed_orphan_refused(self):
        item = self.reproduce()
        for field, value in (("financial_id", "bank"), ("reconciled", 1), ("amount", 20000)):
            setattr(self.credit, field, value)
            self.s.flush()
            with self.assertRaises(UnsafeRepair):
                repair_transfer(self.s, item["transaction_id"], item["confirmation"])
            self.s.rollback()
