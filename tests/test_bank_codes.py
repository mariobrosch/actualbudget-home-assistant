"""Exercise the actualpy transaction validator without sending a bank request."""

from datetime import date
import unittest
from unittest.mock import Mock

from pydantic import ValidationError

from custom_components.actualbudget.bank_sync import BALANCE_TYPES, BankCompatibleActual, sync_error


class BankCodeTests(unittest.TestCase):
    def fetch(self, code):
        client = Mock(api_url="https://example.invalid")
        client._requests_session.post.return_value.json.return_value = {
            "status": "ok",
            "data": {
                "balances": [{"balanceType": code,
                              "balanceAmount": {"amount": "123.45", "currency": "EUR"}}],
                "startingBalance": 12345,
                "transactions": {"all": [], "booked": [], "pending": []},
            },
        }
        result = BankCompatibleActual.bank_sync_transactions(
            client, "gocardless", "account", date(2026, 1, 1), "req"
        )
        client._requests_session.post.assert_called_once()
        return result.data

    def test_balance_codes(self):
        for code, expected in {**BALANCE_TYPES, "interimAvailable": "interimAvailable"}.items():
            with self.subTest(code=code):
                data = self.fetch(code)
                self.assertEqual(data.balances[0].balance_type.value, expected)
                self.assertEqual(data.starting_balance, 12345)

    def test_unknown_code_remains_invalid(self):
        with self.assertRaises(ValidationError) as caught:
            self.fetch("PRIVATE")
        message = sync_error(caught.exception)
        self.assertIn("unsupported balance type", message)
        self.assertNotIn("PRIVATE", message)
