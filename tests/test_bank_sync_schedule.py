"""Verify bank sync scheduling without contacting Actual or a bank."""

from asyncio import Event, create_task
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers.frame import async_setup as setup_frame

from custom_components.actualbudget import coordinator


class BankSyncScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.hass = HomeAssistant(directory)
        setup_frame(self.hass)
        self.addAsyncCleanup(self.hass.async_stop, force=True)
        self.api = Mock(run_bank_sync=AsyncMock(), close=AsyncMock())
        self.coordinator = coordinator.ActualBudgetCoordinator(self.hass, self.api)
        self.coordinator.async_refresh = AsyncMock()
        self.entry = Mock(
            entry_id="test", options={}, state=config_entries.ConfigEntryState.LOADED,
        )
        self.timer = self.enterContext(
            patch.object(coordinator, "async_track_time_interval")
        )

    def register_timer(self):
        self.entry.options["bank_sync_interval"] = 30
        self.coordinator.start_bank_sync_schedule(self.entry)
        return self.timer.call_args.args[1]

    async def test_unset_and_off_register_no_timer(self):
        self.coordinator.start_bank_sync_schedule(self.entry)
        self.entry.options["bank_sync_interval"] = 0
        self.coordinator.start_bank_sync_schedule(self.entry)
        self.timer.assert_not_called()
        self.api.run_bank_sync.assert_not_awaited()

    async def test_timer_runs_bank_sync_then_refresh_and_registers_cleanup(self):
        tick = self.register_timer()
        self.assertEqual(self.timer.call_args.args[2], timedelta(minutes=30))
        self.entry.async_on_unload.assert_called_once_with(self.timer.return_value)
        self.api.run_bank_sync.assert_not_awaited()
        await tick(datetime.now(timezone.utc))
        self.api.run_bank_sync.assert_awaited_once()
        self.assertIsNotNone(self.coordinator.last_bank_sync)
        self.coordinator.async_refresh.assert_awaited_once()
        self.assertFalse(self.coordinator.syncing)

    async def test_timer_skips_busy_and_unloading_entries(self):
        tick = self.register_timer()
        started = Event()
        finish = Event()

        async def running_action():
            started.set()
            await finish.wait()

        task = create_task(self.coordinator.async_run_sync(running_action))
        await started.wait()
        await tick(datetime.now(timezone.utc))
        finish.set()
        await task
        self.entry.state = config_entries.ConfigEntryState.UNLOAD_IN_PROGRESS
        await tick(datetime.now(timezone.utc))
        self.api.run_bank_sync.assert_not_awaited()

    async def test_failure_does_not_prevent_next_scheduled_run(self):
        tick = self.register_timer()
        self.api.run_bank_sync.side_effect = [RuntimeError("test failure"), None]
        with self.assertLogs(coordinator.__name__, level="ERROR"):
            await tick(datetime.now(timezone.utc))
        self.assertFalse(self.coordinator.syncing)
        self.assertIsNone(self.coordinator.last_bank_sync)
        self.coordinator.async_refresh.assert_not_awaited()
        await tick(datetime.now(timezone.utc))
        self.coordinator.async_refresh.assert_awaited_once()


class BankSyncOptionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_presets_are_available_and_saving_keeps_other_options(self):
        from custom_components.actualbudget.config_flow import BankSyncOptionsFlow

        options = BankSyncOptionsFlow()
        options.hass = Mock()
        options.handler = "test-entry"
        options.hass.config_entries.async_get_known_entry.return_value = Mock(
            options={"existing_option": True}
        )
        form = await options.async_step_init()
        self.assertEqual(form["data_schema"]({}), {"bank_sync_interval": "0"})
        self.assertEqual(
            form["data_schema"]({"bank_sync_interval": "60"}),
            {"bank_sync_interval": "60"},
        )
        result = await options.async_step_init({"bank_sync_interval": "60"})
        self.assertEqual(
            result["data"], {"existing_option": True, "bank_sync_interval": 60}
        )
