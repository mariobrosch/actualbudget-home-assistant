"""Configure an Actual Budget server and its budget credentials."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .actualbudget import ActualBudget, source_id
from .const import (
    AUTH_API_KEY,
    AUTH_PASSWORD,
    BANK_SYNC_INTERVALS,
    CONFIG_API_KEY,
    CONFIG_AUTH_METHOD,
    CONFIG_CERT,
    CONFIG_ENCRYPT_PASSWORD,
    CONFIG_ENDPOINT,
    CONFIG_FILE,
    CONFIG_PASSWORD,
    CONFIG_PREFIX,
    CONFIG_SKIP_VALIDATE_CERT,
    CONFIG_SOURCE_ID,
    CONFIG_UNIT,
    DOMAIN,
    OPTION_BANK_SYNC_INTERVAL,
)

AUTH_FIELDS = {
    vol.Required(CONFIG_ENDPOINT): str,
    vol.Required(CONFIG_AUTH_METHOD, default=AUTH_PASSWORD): SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=AUTH_PASSWORD, label="Password"),
                SelectOptionDict(value=AUTH_API_KEY, label="API key"),
            ],
            translation_key="auth_method",
        )
    ),
    vol.Optional(CONFIG_PASSWORD): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
    vol.Optional(CONFIG_API_KEY): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
}

RECONFIGURE_SCHEMA = vol.Schema(AUTH_FIELDS)
DATA_SCHEMA = RECONFIGURE_SCHEMA.extend(
    {
        vol.Required(CONFIG_FILE): str,
        vol.Required(CONFIG_UNIT, default="€"): str,
        vol.Required(CONFIG_SKIP_VALIDATE_CERT, default=False): bool,
        vol.Optional(CONFIG_CERT): str,
        vol.Optional(CONFIG_ENCRYPT_PASSWORD): str,
        vol.Optional(CONFIG_PREFIX, default="actualbudget"): str,
    }
)


def _with_credentials(
    previous: Mapping[str, Any], user_input: Mapping[str, Any]
) -> dict[str, Any]:
    """Retain a credential only when the user keeps the same auth method."""
    method = user_input.get(CONFIG_AUTH_METHOD, AUTH_PASSWORD)
    credential_field = CONFIG_API_KEY if method == AUTH_API_KEY else CONFIG_PASSWORD
    credential = user_input.get(credential_field)
    if not credential and method == previous.get(CONFIG_AUTH_METHOD, AUTH_PASSWORD):
        credential = previous.get(credential_field)

    config = {**previous, **user_input, CONFIG_AUTH_METHOD: method}
    config.pop(CONFIG_PASSWORD, None)
    config.pop(CONFIG_API_KEY, None)
    if credential:
        config[credential_field] = credential
    return config


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure Actual Budget with a password or a budget-scoped API key."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return BankSyncOptionsFlow()

    async def async_step_user(self, user_input=None):
        return await self._async_configure("user", DATA_SCHEMA, user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self._async_configure(
            "reconfigure", RECONFIGURE_SCHEMA, user_input, self._get_reconfigure_entry()
        )

    async def _async_configure(self, step_id, schema, user_input, entry=None):
        previous = entry.data if entry is not None else {}
        errors = {}
        if user_input is not None:
            config = _with_credentials(previous, user_input)
            endpoint = config[CONFIG_ENDPOINT].strip().rstrip("/")
            config[CONFIG_ENDPOINT] = endpoint
            try:
                parsed = urlparse(endpoint)
                port = parsed.port
                if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                    raise ValueError
            except ValueError:
                errors[CONFIG_ENDPOINT] = "invalid_endpoint"

            credential_field = (
                CONFIG_API_KEY if config[CONFIG_AUTH_METHOD] == AUTH_API_KEY else CONFIG_PASSWORD
            )
            if not config.get(credential_field):
                errors[credential_field] = "missing_credential"

            if not errors:
                file = config[CONFIG_FILE]
                unique_id = f"{endpoint.lower()}_{file.lower()}"
                if entry is None:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                elif any(
                    other.entry_id != entry.entry_id and other.unique_id == unique_id
                    for other in self._async_current_entries(include_ignore=False)
                ):
                    return self.async_abort(reason="already_configured")

                if error := await ActualBudget.from_config(self.hass, config).test_connection():
                    errors["base"] = error
                elif entry is not None:
                    config[CONFIG_SOURCE_ID] = source_id(previous)
                    return self.async_update_reload_and_abort(
                        entry, unique_id=unique_id, data=config
                    )
                else:
                    host = f"{parsed.hostname}:{port}" if port is not None else parsed.hostname
                    return self.async_create_entry(title=f"{host} {file}", data=config)

        suggestions = {**previous, **(user_input or {})}
        for field in (CONFIG_PASSWORD, CONFIG_API_KEY, CONFIG_ENCRYPT_PASSWORD):
            suggestions.pop(field, None)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggestions),
            errors=errors,
        )

# Older Home Assistant versions use an entry update listener for the reload.
OptionsFlowBase = getattr(config_entries, "OptionsFlowWithReload", config_entries.OptionsFlow)


class BankSyncOptionsFlow(OptionsFlowBase):
    """Choose how often to sync linked bank accounts for this budget."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self.config_entry.options,
                    OPTION_BANK_SYNC_INTERVAL: int(user_input[OPTION_BANK_SYNC_INTERVAL]),
                },
            )

        saved = self.config_entry.options.get(OPTION_BANK_SYNC_INTERVAL, 0)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(OPTION_BANK_SYNC_INTERVAL, default=str(saved)): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(minutes) for minutes in BANK_SYNC_INTERVALS],
                        translation_key="bank_sync_interval",
                    )
                ),
            }),
        )
