"""Service actions for ActualBudget integration."""

from __future__ import annotations
import logging

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .actualbudget import ActualBudget
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    DOMAIN,
)
from .coordinator import ActualBudgetCoordinator
from .writes import budget_month, monetary_amount, write_budget, write_transactions

_LOGGER = logging.getLogger(__name__)


TRANSACTION_FIELDS = {
    vol.Required("account"): vol.All(cv.string, str.strip, vol.Length(min=1)),
    vol.Required("date"): cv.date,
    vol.Required("amount"): monetary_amount,
    vol.Optional("payee"): cv.string,
    vol.Optional("notes"): cv.string,
    vol.Optional("category"): vol.All(cv.string, str.strip, vol.Length(min=1)),
    vol.Optional("imported_id"): vol.All(cv.string, str.strip, vol.Length(min=1)),
    vol.Optional("cleared", default=False): cv.boolean,
}
TRANSACTION = vol.Schema(TRANSACTION_FIELDS)
ADD_TRANSACTION = TRANSACTION.extend({vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string})
IMPORT_TRANSACTIONS = vol.Schema({
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required("transactions"): vol.All([TRANSACTION], vol.Length(min=1)),
})
SET_BUDGET = vol.Schema({
    vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required("category"): vol.All(cv.string, str.strip, vol.Length(min=1)),
    vol.Required("amount"): monetary_amount,
    vol.Required("months"): vol.All([budget_month], vol.Length(min=1), vol.Unique()),
})


async def _run_sync(
    coordinator: ActualBudgetCoordinator,
    action,
) -> ServiceResponse:
    """Run a sync action with visible in-progress state for dashboard cards."""
    coordinator.set_syncing(True)
    try:
        response = await action()
        await coordinator.async_refresh()
        return response
    finally:
        coordinator.set_syncing(False)


@callback
def _get_entry_data(hass: HomeAssistant, config_entry_id: str) -> dict:
    """Return the stored api + coordinator for a loaded config entry."""
    entry: ConfigEntry | None = hass.config_entries.async_get_entry(config_entry_id)
    if entry is None:
        raise ServiceValidationError("Entry not found")
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError("Entry not loaded")
    return hass.data[DOMAIN][config_entry_id]


@callback
def register_actions(hass: HomeAssistant) -> None:
    """Register custom actions."""
    hass.services.async_register(
        DOMAIN,
        "bank_sync",
        handle_bank_sync,
        schema=vol.Schema(
            {
                vol.Required(ATTR_CONFIG_ENTRY_ID): str,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "budget_sync",
        handle_budget_sync,
        schema=vol.Schema(
            {
                vol.Required(ATTR_CONFIG_ENTRY_ID): str,
            }
        ),
    )

    for name, handler, schema in (
        ("add_transaction", handle_add_transaction, ADD_TRANSACTION),
        ("import_transactions", handle_import_transactions, IMPORT_TRANSACTIONS),
        ("set_budget", handle_set_budget, SET_BUDGET),
    ):
        async_register_admin_service(
            hass, DOMAIN, name, handler, schema, supports_response=SupportsResponse.OPTIONAL
        )


async def handle_bank_sync(call: ServiceCall) -> ServiceResponse:
    """Handle the bank_sync service action call."""
    entry_id = call.data[ATTR_CONFIG_ENTRY_ID]
    _LOGGER.debug("actualbudget.bank_sync invoked for entry %s", entry_id)
    entry_data = _get_entry_data(call.hass, entry_id)
    api: ActualBudget = entry_data["api"]
    coordinator: ActualBudgetCoordinator = entry_data["coordinator"]
    await _run_sync(coordinator, api.run_bank_sync)
    _LOGGER.debug("actualbudget.bank_sync completed for entry %s", entry_id)


async def handle_budget_sync(call: ServiceCall) -> ServiceResponse:
    """Handle the budget_sync service action call."""
    entry_id = call.data[ATTR_CONFIG_ENTRY_ID]
    _LOGGER.debug("actualbudget.budget_sync invoked for entry %s", entry_id)
    entry_data = _get_entry_data(call.hass, entry_id)
    api: ActualBudget = entry_data["api"]
    coordinator: ActualBudgetCoordinator = entry_data["coordinator"]
    await _run_sync(coordinator, api.run_budget_sync)
    _LOGGER.debug("actualbudget.budget_sync completed for entry %s", entry_id)

async def _run_write(call: ServiceCall, operation, *args) -> ServiceResponse:
    entry_data = _get_entry_data(call.hass, call.data[ATTR_CONFIG_ENTRY_ID])
    api: ActualBudget = entry_data["api"]
    return await _run_sync(entry_data["coordinator"], lambda: api.write(operation, *args))


async def handle_add_transaction(call: ServiceCall) -> ServiceResponse:
    """Add one transaction to the selected budget."""
    transaction = {key: value for key, value in call.data.items() if key != ATTR_CONFIG_ENTRY_ID}
    return await _run_write(call, write_transactions, [transaction])


async def handle_import_transactions(call: ServiceCall) -> ServiceResponse:
    """Import a batch of transactions to the selected budget."""
    return await _run_write(call, write_transactions, call.data["transactions"])


async def handle_set_budget(call: ServiceCall) -> ServiceResponse:
    """Set one category allocation across selected months."""
    return await _run_write(
        call, write_budget, call.data["category"], call.data["amount"], call.data["months"]
    )
