"""The actualbudget integration."""

from __future__ import annotations
from asyncio import CancelledError
import logging
from pathlib import Path
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (HomeAssistant)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .actions import register_actions
from .actualbudget import ActualBudget, source_id
from .const import DOMAIN
from .coordinator import ActualBudgetCoordinator

__version__ = "4.5.3"
_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = ["sensor", "binary_sensor"]


async def async_setup(hass: HomeAssistant, config: ConfigType):
    """Start configuring the API."""
    _LOGGER.debug("Start 'async_setup'...")

    hass.data.setdefault(DOMAIN, {})

    await hass.http.async_register_static_paths([
        StaticPathConfig("/actualbudget/actualbudget-card.js",
                         str(Path(__file__).with_name("actualbudget-card.js")), False)
    ])
    add_extra_js_url(hass, f"/actualbudget/actualbudget-card.js?v={__version__}")
    register_actions(hass)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the component from a config entry."""
    api = ActualBudget.from_config(hass, entry.data, entry_id=entry.entry_id)

    coordinator = ActualBudgetCoordinator(hass, api)
    coordinator.dashboard_id = entry.entry_id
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

    # Upgrade only the old integration defaults. Respect explicit user choices.
    registry = er.async_get(hass)
    for key in ("recent_transactions", "upcoming_payments"):
        unique_id = f"{DOMAIN}-dashboard-{entry.entry_id}-{key}"
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        entity = registry.async_get(entity_id) if entity_id else None
        if entity and entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(entity_id, disabled_by=None)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start_bank_sync_schedule(entry)
    if not hasattr(config_entries, "OptionsFlowWithReload"):
        entry.async_on_unload(entry.add_update_listener(_reload_entry))
    return True


async def _reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry_data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if entry_data is not None:
            await entry_data["coordinator"].async_close()
    return unloaded
