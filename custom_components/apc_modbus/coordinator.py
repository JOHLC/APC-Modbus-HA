"""Coordinator for APC Modbus polling."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import ApcModbusClient, ApcModbusConnectionError, ApcModbusInvalidResponseError
from .const import CONF_RESPONSE_TIMEOUT, CONF_SCAN_INTERVAL, CONF_UNIT_ID, DEFAULT_TIMEOUT, DOMAIN, MIN_SCAN_INTERVAL, get_entry_value
from .models import ApcModbusData, ApcModbusDeviceDetails
from .register_map import REGISTER_MAP

_LOGGER = logging.getLogger(__name__)


class ApcModbusCoordinator(DataUpdateCoordinator[ApcModbusData]):
    """Coordinate APC Modbus polling."""

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """Initialize coordinator."""

        self.config_entry = config_entry
        port = int(get_entry_value(config_entry, "port"))
        unit_id = int(get_entry_value(config_entry, CONF_UNIT_ID))
        scan_interval = max(MIN_SCAN_INTERVAL, int(get_entry_value(config_entry, CONF_SCAN_INTERVAL)))
        self._client = ApcModbusClient(
            host=get_entry_value(config_entry, "host"),
            port=port,
            unit_id=unit_id,
            timeout=int(get_entry_value(config_entry, CONF_RESPONSE_TIMEOUT) or DEFAULT_TIMEOUT),
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({config_entry.title})",
            config_entry=config_entry,
            update_interval=timedelta(seconds=scan_interval),
            always_update=False,
        )

    async def _async_update_data(self) -> ApcModbusData:
        """Fetch data from the UPS."""

        try:
            results = await self.hass.async_add_executor_job(self._client.poll, REGISTER_MAP)
        except (ApcModbusConnectionError, ApcModbusInvalidResponseError) as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:
            raise UpdateFailed(f"Unexpected APC Modbus update error: {err}") from err

        return ApcModbusData(
            device=ApcModbusDeviceDetails(
                model=_clean_string(results.get("model_str", {}).get("value")),
                sku=_clean_string(results.get("sku_str", {}).get("value")),
                serial=_clean_string(results.get("serial_str", {}).get("value")),
                firmware=_clean_string(results.get("firmware_str", {}).get("value")),
            ),
            results=results,
        )


def _clean_string(value: object) -> str | None:
    """Normalize a string result."""

    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None
