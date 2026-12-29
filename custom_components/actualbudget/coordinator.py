"""DataUpdateCoordinator for the ActualBudget integration."""

from __future__ import annotations

from asyncio import Lock
from datetime import datetime, timedelta, timezone
import logging
from time import monotonic

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .actualbudget import ActualBudget, BudgetData, classify_error
from .const import OPTION_BANK_SYNC_INTERVAL

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(minutes=60)


class ActualBudgetCoordinator(DataUpdateCoordinator[BudgetData]):
    """Single source of truth for all ActualBudget sensor data."""

    def __init__(self, hass: HomeAssistant, api: ActualBudget) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="ActualBudget",
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        self.last_refresh: datetime | None = None
        self.last_bank_sync: str | None = None
        self.syncing: bool = False
        self._operation_lock = Lock()
        self._closing = False
        self.last_attempt: datetime | None = None
        self.last_error: str | None = None
        self.last_update_duration: float | None = None

    def set_syncing(self, value: bool) -> None:
        """Update the syncing flag and push to listeners immediately."""
        if self.syncing == value:
            return
        self.syncing = value
        self.async_update_listeners()

    def start_bank_sync_schedule(self, entry: ConfigEntry) -> None:
        """Register this entry's timer when automatic bank sync is enabled."""
        minutes = entry.options.get(OPTION_BANK_SYNC_INTERVAL, 0)
        if not minutes:
            return

        async def scheduled_bank_sync(_now: datetime) -> None:
            if entry.state is not ConfigEntryState.LOADED or self._operation_lock.locked():
                return
            try:
                await self.async_bank_sync()
            except Exception:
                _LOGGER.exception("Scheduled bank sync failed for %s", entry.title)

        entry.async_on_unload(
            async_track_time_interval(
                self.hass,
                scheduled_bank_sync,
                timedelta(minutes=minutes),
                name=f"Actual Budget bank sync ({entry.entry_id})",
                cancel_on_shutdown=True,
            )
        )

    async def async_bank_sync(self):
        """Timestamp successful bank imports independently of sensor refreshes."""
        async def import_bank():
            await self.api.run_bank_sync()
            self.last_bank_sync = datetime.now(timezone.utc).isoformat()

        await self.async_run_sync(import_bank)

    async def async_run_sync(self, action):
        """Serialize service actions and refresh sensors after a successful sync."""
        async with self._operation_lock:
            if self._closing:
                raise ServiceValidationError("Actual Budget entry is unloading")
            self.set_syncing(True)
            try:
                response = await action()
                await self.async_refresh()
                return response
            finally:
                self.set_syncing(False)

    async def async_close(self) -> None:
        """Wait for an active sync before closing this entry's client."""
        self._closing = True
        async with self._operation_lock:
            await self.api.close()

    async def _async_update_data(self) -> BudgetData:
        self.last_attempt = datetime.now(timezone.utc)
        started = monotonic()
        try:
            data = await self.api.fetch_all()
        except Exception as err:
            self.last_error = classify_error(err)
            raise UpdateFailed(f"Error fetching ActualBudget data: {err}") from err
        finally:
            self.last_update_duration = monotonic() - started
        self.last_error = None
        self.last_refresh = datetime.now(timezone.utc)
        return data
