"""Config flow for APC Modbus."""

from __future__ import annotations

from typing import Any
import logging
import re

import voluptuous as vol

from homeassistant.config_entries import CONN_CLASS_LOCAL_POLL, ConfigFlow, ConfigEntry, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import device_registry as dr, selector

from .client import ApcModbusClient, ApcModbusConnectionError, ApcModbusInvalidResponseError
from .const import (
    CONF_MAC,
    CONF_RESPONSE_TIMEOUT,
    CONF_SCAN_INTERVAL,
    CONF_UNIT_ID,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT_ID,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MAX_RESPONSE_TIMEOUT,
    MIN_SCAN_INTERVAL,
    MIN_RESPONSE_TIMEOUT,
    get_entry_value,
)
from .register_map import get_validation_map

_LOGGER = logging.getLogger(__name__)
_NON_HEX_MAC_CHARS = re.compile(r"[^0-9A-Fa-f]")


class InvalidMacAddressError(ValueError):
    """Raised when the configured MAC address is invalid."""


def _number_box_selector(min_value: int, max_value: int):
    """Return a number selector rendered as an input box."""

    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=min_value,
            max=max_value,
            step=1,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _normalize_mac_address(value: Any) -> str | None:
    """Normalize an optional MAC address to Home Assistant's canonical format."""

    raw_value = str(value or "").strip()
    if not raw_value:
        return None

    compact_value = _NON_HEX_MAC_CHARS.sub("", raw_value)
    if len(compact_value) != 12:
        raise InvalidMacAddressError

    return dr.format_mac(compact_value)


def _normalize_input(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize selector-backed numeric values to integers."""

    normalized = dict(user_input)
    normalized[CONF_PORT] = int(normalized[CONF_PORT])
    normalized[CONF_UNIT_ID] = int(normalized[CONF_UNIT_ID])
    normalized[CONF_SCAN_INTERVAL] = max(MIN_SCAN_INTERVAL, int(normalized[CONF_SCAN_INTERVAL]))
    normalized[CONF_RESPONSE_TIMEOUT] = int(normalized.get(CONF_RESPONSE_TIMEOUT, DEFAULT_TIMEOUT))
    normalized_mac = _normalize_mac_address(normalized.get(CONF_MAC))
    normalized[CONF_MAC] = normalized_mac
    return normalized


def _build_schema(user_input: dict[str, Any] | None = None) -> vol.Schema:
    """Build the config flow form schema."""

    data = user_input or {}
    return vol.Schema(
        {
            vol.Required(CONF_NAME, default=data.get(CONF_NAME, DEFAULT_NAME)): str,
            vol.Required(CONF_HOST, default=data.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=data.get(CONF_PORT, DEFAULT_PORT)): _number_box_selector(
                1, 65535
            ),
            vol.Required(
                CONF_UNIT_ID,
                default=data.get(CONF_UNIT_ID, DEFAULT_UNIT_ID),
            ): _number_box_selector(1, 247),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): _number_box_selector(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL),
            vol.Required(
                CONF_RESPONSE_TIMEOUT, default=data.get(CONF_RESPONSE_TIMEOUT, DEFAULT_TIMEOUT)
            ): _number_box_selector(MIN_RESPONSE_TIMEOUT, MAX_RESPONSE_TIMEOUT),
            vol.Optional(CONF_MAC, default=data.get(CONF_MAC, "")): str,
        }
    )


def _build_options_schema(
    config_entry: ConfigEntry,
    user_input: dict[str, Any] | None = None,
) -> vol.Schema:
    """Build the options flow form schema."""

    data = user_input or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_HOST,
                default=data.get(CONF_HOST, get_entry_value(config_entry, CONF_HOST)),
            ): str,
            vol.Required(
                CONF_PORT,
                default=data.get(CONF_PORT, get_entry_value(config_entry, CONF_PORT)),
            ): _number_box_selector(1, 65535),
            vol.Required(
                CONF_UNIT_ID,
                default=data.get(CONF_UNIT_ID, get_entry_value(config_entry, CONF_UNIT_ID)),
            ): _number_box_selector(1, 247),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=data.get(
                    CONF_SCAN_INTERVAL,
                    get_entry_value(config_entry, CONF_SCAN_INTERVAL),
                ),
            ): _number_box_selector(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL),
            vol.Required(
                CONF_RESPONSE_TIMEOUT,
                default=data.get(CONF_RESPONSE_TIMEOUT, get_entry_value(config_entry, CONF_RESPONSE_TIMEOUT) or DEFAULT_TIMEOUT),
            ): _number_box_selector(MIN_RESPONSE_TIMEOUT, MAX_RESPONSE_TIMEOUT),
            vol.Optional(
                CONF_MAC,
                default=data.get(CONF_MAC, get_entry_value(config_entry, CONF_MAC) or ""),
            ): str,
        }
    )


class ApcModbusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle an APC Modbus config flow."""

    VERSION = 1
    CONNECTION_CLASS = CONN_CLASS_LOCAL_POLL

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Get the APC Modbus options flow."""

        return ApcModbusOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""

        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                normalized_input = _normalize_input(user_input)
                validation = await self.hass.async_add_executor_job(
                    self._validate_input,
                    normalized_input,
                )
            except InvalidMacAddressError:
                errors[CONF_MAC] = "invalid_mac"
            except ApcModbusConnectionError:
                errors["base"] = "cannot_connect"
            except ApcModbusInvalidResponseError:
                errors["base"] = "invalid_response"
            except Exception:
                _LOGGER.exception("Unexpected APC Modbus config flow error")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(validation.unique_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=normalized_input[CONF_NAME], data=normalized_input)

        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema(user_input),
            errors=errors,
        )

    @staticmethod
    def _validate_input(user_input: dict[str, Any]):
        """Validate user input against the UPS."""

        client = ApcModbusClient(
            host=user_input[CONF_HOST],
            port=int(user_input[CONF_PORT]),
            unit_id=int(user_input[CONF_UNIT_ID]),
            timeout=user_input.get(CONF_RESPONSE_TIMEOUT, DEFAULT_TIMEOUT),
        )
        return client.validate(get_validation_map())


class ApcModbusOptionsFlow(OptionsFlow):
    """Handle APC Modbus options."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize options flow."""

        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Manage APC Modbus options."""

        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                normalized_input = _normalize_input(user_input)
                merged_input = {
                    **self._config_entry.data,
                    **self._config_entry.options,
                    **normalized_input,
                }
                validation = await self.hass.async_add_executor_job(
                    ApcModbusConfigFlow._validate_input,
                    merged_input,
                )
            except InvalidMacAddressError:
                errors[CONF_MAC] = "invalid_mac"
            except ApcModbusConnectionError:
                errors["base"] = "cannot_connect"
            except ApcModbusInvalidResponseError:
                errors["base"] = "invalid_response"
            except Exception:
                _LOGGER.exception("Unexpected APC Modbus options flow error")
                errors["base"] = "unknown"
            else:
                if self._config_entry.unique_id and validation.unique_id != self._config_entry.unique_id:
                    errors["base"] = "different_device"
                else:
                    return self.async_create_entry(title="", data=normalized_input)

        return self.async_show_form(
            step_id="init",
            data_schema=_build_options_schema(self._config_entry, user_input),
            errors=errors,
        )
