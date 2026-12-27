"""Verify Actual credentials and Home Assistant reconfiguration."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from custom_components.actualbudget import actualbudget, config_flow


class AuthenticationTests(unittest.TestCase):
    def test_legacy_entry_uses_password(self):
        data = {"endpoint": "https://actual.example", "file": "budget", "password": "old"}
        client = actualbudget.ActualBudget.from_config(None, data)
        with patch.object(actualbudget, "Actual", new_callable=MagicMock) as actual:
            client._create_session("/tmp")
        self.assertEqual(actual.call_args.kwargs["password"], "old")
        self.assertIsNone(actual.call_args.kwargs["token"])

    def test_key_entry_uses_actualpy_token(self):
        data = {
            "endpoint": "https://actual.example", "file": "budget",
            "auth_method": "api_key", "api_key": "test-key", "password": "unused",
        }
        client = actualbudget.ActualBudget.from_config(None, data)
        with patch.object(actualbudget, "Actual", new_callable=MagicMock) as actual:
            client._create_session("/tmp")
        self.assertIsNone(actual.call_args.kwargs["password"])
        self.assertEqual(actual.call_args.kwargs["token"], "test-key")


class ReconfigureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = {
            "endpoint": "https://old.example:5006",
            "file": "budget",
            "password": "old",
            "prefix": "custom",
            "encrypt_password": "encrypted",
        }
        self.entry = SimpleNamespace(
            entry_id="current", data=self.data, unique_id="https://old.example:5006_budget"
        )
        self.flow = config_flow.ConfigFlow()
        self.flow.hass = Mock()
        self.flow._get_reconfigure_entry = Mock(return_value=self.entry)
        self.flow._async_current_entries = Mock(return_value=[self.entry])
        self.flow.async_update_reload_and_abort = Mock(return_value={"type": "abort"})
        self.client = Mock(test_connection=AsyncMock(return_value=None))
        self.client_from_config = self.enterContext(
            patch.object(actualbudget.ActualBudget, "from_config", return_value=self.client)
        )

    async def test_switch_to_key_keeps_entry_budget_options_and_entity_identity(self):
        await self.flow.async_step_reconfigure({
            "endpoint": "https://new.example/",
            "auth_method": "api_key",
            "api_key": "new-key",
        })
        update = self.flow.async_update_reload_and_abort.call_args
        self.assertIs(update.args[0], self.entry)
        self.assertEqual(update.kwargs["unique_id"], "https://new.example_budget")
        config = update.kwargs["data"]
        self.assertNotIn("password", config)
        self.assertEqual(config["api_key"], "new-key")
        self.assertEqual(config["file"], self.data["file"])
        self.assertEqual(config["prefix"], self.data["prefix"])
        self.assertEqual(config["encrypt_password"], self.data["encrypt_password"])
        self.assertEqual(actualbudget.source_id(config), actualbudget.source_id(self.data))

    async def test_bad_key_leaves_entry_untouched(self):
        self.client.test_connection.return_value = "failed_auth"
        result = await self.flow.async_step_reconfigure({
            "endpoint": self.data["endpoint"], "auth_method": "api_key", "api_key": "bad",
        })
        self.assertEqual(result["errors"], {"base": "failed_auth"})
        self.flow.async_update_reload_and_abort.assert_not_called()
        self.assertEqual(self.entry.data["password"], "old")

    async def test_omitting_key_cannot_reuse_password(self):
        result = await self.flow.async_step_reconfigure({
            "endpoint": self.data["endpoint"], "auth_method": "api_key",
        })
        self.assertEqual(result["errors"], {"api_key": "missing_credential"})
        self.client_from_config.assert_not_called()

    async def test_unchanged_method_can_keep_saved_password(self):
        await self.flow.async_step_reconfigure({
            "endpoint": self.data["endpoint"], "auth_method": "password",
        })
        config = self.flow.async_update_reload_and_abort.call_args.kwargs["data"]
        self.assertEqual(config["password"], self.data["password"])

    async def test_switch_back_to_password_discards_stored_key(self):
        self.entry.data = {
            "endpoint": self.data["endpoint"], "file": "budget",
            "auth_method": "api_key", "api_key": "old-key",
        }
        await self.flow.async_step_reconfigure({
            "endpoint": self.data["endpoint"], "auth_method": "password",
            "password": "new-password",
        })
        config = self.flow.async_update_reload_and_abort.call_args.kwargs["data"]
        self.assertNotIn("api_key", config)
        self.assertEqual(config["password"], "new-password")
