"""Regression tests for sensor discovery, client sessions, and budget queries."""

from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from actual.database import Preferences
from requests.exceptions import HTTPError
from sqlalchemy.exc import InterfaceError
from sqlmodel import Session, SQLModel, create_engine

from custom_components.actualbudget import actualbudget, sensor
from custom_components.actualbudget.balances import BudgetData, read_balances


class SensorDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_adds_new_categories_on_refresh_once(self):
        coordinator = Mock()
        coordinator.data = BudgetData(accounts={"Checking": None})
        entry = Mock(entry_id="entry", data={})
        hass = SimpleNamespace(data={"actualbudget": {"entry": {
            "coordinator": coordinator, "unique_source_id": "source",
        }}})
        add_entities = Mock()

        await sensor.async_setup_entry(hass, entry, add_entities)
        listener = coordinator.async_add_listener.call_args.args[0]
        self.assertEqual(len(add_entities.call_args_list[-1].args[0]), 1)
        coordinator.data = BudgetData(
            accounts={"Checking": None}, budgets={"Groceries": None}
        )
        listener()
        discovered = add_entities.call_args.args[0]
        self.assertEqual([entity.name for entity in discovered], ["budget_Groceries"])
        listener()
        self.assertEqual(add_entities.call_count, 3)
        entry.async_on_unload.assert_called_once_with(
            coordinator.async_add_listener.return_value
        )


class ClientSessionTests(unittest.TestCase):
    def make_client(self, entry_id):
        hass = SimpleNamespace(config=SimpleNamespace(path=lambda key: f"/config/{key}"))
        return actualbudget.ActualBudget(
            hass, "https://actual.example", "password", "budget", None, None,
            entry_id=entry_id,
        )

    def make_actual(self):
        actual = MagicMock()
        actual._file.file_id = "same-file"
        actual.validate.return_value.data.validated = True
        return actual

    def test_entries_and_connection_tests_use_separate_caches(self):
        first, second, probe = [self.make_actual() for _ in range(3)]
        with patch.object(actualbudget, "Actual", side_effect=[first, second, probe]):
            self.make_client("first")._create_session()
            self.make_client("second")._create_session()
            self.assertIsNone(self.make_client(None)._test_connection_sync())
        self.assertNotEqual(first._data_dir, second._data_dir)
        self.assertNotIn(probe._data_dir, {first._data_dir, second._data_dir})
        self.assertFalse(probe._data_dir.exists())
        probe.__exit__.assert_called_once_with(None, None, None)

    def test_failed_validation_releases_the_session(self):
        actual = self.make_actual()
        actual.validate.return_value.data.validated = False
        with patch.object(actualbudget, "Actual", return_value=actual):
            self.assertEqual(self.make_client(None)._test_connection_sync(), "failed_auth")
        actual.__exit__.assert_called_once_with(None, None, None)

    def test_database_failure_discards_session_and_next_refresh_recovers(self):
        client = self.make_client("entry")
        first, second = self.make_actual(), self.make_actual()
        second.info.side_effect = HTTPError("Version endpoint unavailable")
        snapshot = BudgetData()
        with (
            patch.object(actualbudget, "Actual", side_effect=[first, second]),
            patch.object(actualbudget, "read_balances", side_effect=[
                InterfaceError("select", {}, RuntimeError("SQLite unavailable")),
                snapshot,
            ]),
        ):
            with self.assertRaises(InterfaceError):
                client._fetch_all_sync()
            self.assertIsNone(client.actual)
            self.assertIs(client._fetch_all_sync(), snapshot)
        first.__exit__.assert_called_once_with(None, None, None)
        self.assertEqual(client.reconnect_count, 1)
        self.assertIsNone(snapshot.server_version)


class BalanceQueryTests(unittest.TestCase):
    def test_tracking_totals_and_uncategorized_transactions(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        with engine.begin() as connection:
            rows = (
                "INSERT INTO accounts (id,name,offbudget,closed,tombstone) VALUES "
                "('a','Checking',0,0,0),('b','Loan',1,0,0)",

                "INSERT INTO category_groups (id,name,is_income,hidden,tombstone) "
                "VALUES ('expenses','Expenses',0,0,0),('income','Income',1,0,0)",

                "INSERT INTO categories (id,name,cat_group,is_income,hidden,tombstone) "
                "VALUES ('food','Food','expenses',0,0,0),('salary','Salary','income',1,0,0)",

                "INSERT INTO category_mapping (id,transferId) "
                "VALUES ('old-food','food'),('salary','salary'),('deleted',NULL)",

                "INSERT INTO reflect_budgets (id,month,category,amount,carryover) "
                "VALUES ('f',202612,'food',20000,0),('s',202612,'salary',100000,0)",

                "INSERT INTO transactions "
                "(id,acct,isChild,isParent,parent_id,category,amount,date,tombstone) VALUES "
                "('pay','a',0,0,NULL,'salary',100000,20261201,0),"
                "('parent','a',0,1,NULL,NULL,-1000,20261201,0),"
                "('child','a',1,0,'parent','old-food',-400,20261201,0),"
                "('orphan','a',1,0,'missing',NULL,-700,20261201,0),"
                "('deleted-parent','a',0,1,NULL,NULL,-500,20261201,1),"
                "('deleted-child','a',1,0,'deleted-parent',NULL,-500,20261201,0),"
                "('uncategorized','a',0,0,NULL,NULL,-600,20261201,0),"
                "('mapped-null','a',0,0,NULL,'deleted',-100,20261201,0),"
                "('off-budget','b',0,0,NULL,NULL,-25000000,20261201,0)",

                "INSERT INTO transactions "
                "(id,acct,isChild,isParent,category,amount,date,tombstone,transferred_id) VALUES "
                "('internal','a',0,0,NULL,0,20261201,0,'internal-other'),"
                "('internal-other','a',0,0,NULL,0,20261201,0,'internal'),"
                "('external','a',0,0,NULL,0,20261201,0,'external-other'),"
                "('external-other','b',0,0,NULL,0,20261201,0,'external')",
            )
            for statement in rows:
                connection.exec_driver_sql(statement)
        with Session(engine) as session:
            session.add(Preferences(id="budgetType", value="tracking"))
            session.commit()
            data = read_balances(session, date(2026, 12, 26))

        self.assertEqual(data.uncategorized_count, 3)
        self.assertEqual(data.tracking_summary.income, 1000)
        self.assertEqual(data.tracking_summary.expenses, 4)
        self.assertEqual(data.tracking_summary.projected_savings, 800)
        self.assertEqual(data.accounts["Loan"].balance, -250000)
        self.assertEqual(data.dashboard["monthly_budget"][0], 200)
        self.assertEqual(data.dashboard["monthly_remaining"][0], 196)
        self.assertEqual(data.dashboard["monthly_spending"][1]["daily"]["2026-12-01"], 4)
        self.assertEqual(data.dashboard["total_balance"][0], 983)
        self.assertEqual(len(data.dashboard["recent_transactions"][1]["recent_transactions"]), 5)

    def test_fixed_payment_forecast(self):
        import json
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO accounts (id,name,offbudget,closed,tombstone) "
                                 "VALUES ('a','Checking',0,0,0)")
            conditions = [{"field": key, "value": value, "op": "is"} for key, value in
                          (("acct", "a"), ("amount", -1250), ("date", "2026-12-28"))]
            conn.exec_driver_sql("INSERT INTO rules (id,conditions) VALUES ('r',?)",
                                 (json.dumps(conditions),))
            conn.exec_driver_sql("INSERT INTO schedules (id,rule,name) VALUES ('s','r','Bill')")
        with Session(engine) as session:
            data = read_balances(session, date(2026, 12, 26))
            self.assertEqual(data.dashboard["month_end_balance"][0], -12.5)
            self.assertEqual(data.dashboard["upcoming_payments"][1]["payments"][0]["label"], "Bill")

    def test_internal_transfer_and_identical_credits(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        SQLModel.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO accounts (id,name,offbudget,closed,tombstone) VALUES "
                                 "('a','Checking',0,0,0),('b','Savings',0,0,0)")
            conn.exec_driver_sql("INSERT INTO category_groups (id,name,is_income,hidden,tombstone) "
                                 "VALUES ('g','Expenses',0,0,0)")
            conn.exec_driver_sql("INSERT INTO categories (id,name,cat_group,is_income,hidden,tombstone) "
                                 "VALUES ('c','Food','g',0,0,0)")
            conn.exec_driver_sql("INSERT INTO category_mapping (id,transferId) VALUES ('c','c')")
            conn.exec_driver_sql(
                "INSERT INTO transactions "
                "(id,acct,amount,date,transferred_id,category,isChild,isParent,tombstone) VALUES "
                "('out','a',-10000,20261225,'in','c',0,0,0),"
                "('in','b',10000,20261226,'out',NULL,0,0,0),"
                "('one','b',10000,20261224,NULL,NULL,0,0,0),"
                "('two','b',10000,20261224,NULL,NULL,0,0,0),"
                "('x','a',-100,20261223,NULL,'c',0,0,0),"
                "('y','a',-200,20261222,NULL,'c',0,0,0),"
                "('z','a',-300,20261221,NULL,'c',0,0,0)"
            )
            conn.exec_driver_sql("UPDATE transactions SET financial_id='bank-1' WHERE id='one'")
        with Session(engine) as session:
            data = read_balances(session, date(2026, 12, 26))
        feed = data.dashboard["recent_transactions"][1]
        latest = feed["recent_transactions"]
        self.assertEqual(latest[0]["label"], "Checking → Savings")
        self.assertTrue(latest[0]["transfer"])
        self.assertEqual(latest[0]["transferred_id"], "out")
        self.assertEqual([r["possible_duplicate"] for r in latest], [False, True, True, False, False])
        self.assertEqual({r["transaction_id"]: r["imported_id"] for r in latest[1:3]},
                         {"one": "bank-1", "two": None})
        self.assertEqual([t["amount"] for t in latest], [100, 100, 100, -1, -2])
        self.assertEqual([t["amount"] for t in feed["without_transfers"]], [100, 100, -1, -2, -3])
        self.assertEqual(data.dashboard["monthly_spending"][0], 6)
