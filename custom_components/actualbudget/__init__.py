"""The actualbudget integration."""

from __future__ import annotations
from asyncio import CancelledError
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (HomeAssistant)
from homeassistant.helpers.typing import ConfigType

from .actions import register_actions
from .actualbudget import ActualBudget, source_id
from .const import DOMAIN
from .coordinator import ActualBudgetCoordinator

__version__ = "3.0.0"
_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = ["sensor", "binary_sensor"]


async def async_setup(hass: HomeAssistant, config: ConfigType):
    """Start configuring the API."""
    _LOGGER.debug("Start 'async_setup'...")

    hass.data.setdefault(DOMAIN, {})

    register_actions(hass)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the component from a config entry."""
    api = ActualBudget.from_config(hass, entry.data, entry_id=entry.entry_id)

    coordinator = ActualBudgetCoordinator(hass, api)
    try:
        await coordinator.async_config_entry_first_refresh()
    except (Exception, CancelledError):
        await api.close()
        raise

    hass.data[DOMAIN][entry.entry_id] = {
        "api": api,
        "coordinator": coordinator,
        "unique_source_id": source_id(entry.data),
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry_data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if entry_data is not None:
            await entry_data["api"].close()
    return unloaded
