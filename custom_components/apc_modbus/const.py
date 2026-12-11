"""Constants for the APC Modbus integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "apc_modbus"
MANUFACTURER = "APC"

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]

CONF_MAC = "mac"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_RESPONSE_TIMEOUT = "response_timeout"
CONF_UNIT_ID = "unit_id"

DEFAULT_NAME = "APC Modbus"
DEFAULT_PORT = 502
DEFAULT_SCAN_INTERVAL = 30
DEFAULT_TIMEOUT = 5
DEFAULT_UNIT_ID = 1
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 3600
MIN_RESPONSE_TIMEOUT = 1
MAX_RESPONSE_TIMEOUT = 30

FALLBACK_MODEL = "APC UPS"

TO_REDACT = {
    "host",
}


def get_entry_value(config_entry, key: str):
    """Return a config value with options overriding data."""

    return config_entry.options.get(key, config_entry.data.get(key))
