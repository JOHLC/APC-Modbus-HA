"""Shared entity helpers for APC Modbus."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_MAC, DOMAIN, FALLBACK_MODEL, MANUFACTURER, get_entry_value
from .coordinator import ApcModbusCoordinator
from .models import ApcModbusData


def get_result(data: ApcModbusData, key: str) -> dict[str, Any]:
    """Return one raw result entry."""

    return data.results.get(key, {})


def get_value(data: ApcModbusData, key: str, field: str | None = None) -> Any:
    """Return a decoded value or nested field."""

    value = get_result(data, key).get("value")
    if field is None:
        return value
    if isinstance(value, dict):
        return value.get(field)
    return None


def has_value(data: ApcModbusData, key: str, field: str | None = None) -> bool:
    """Return whether a result exists and has a value."""

    entry = get_result(data, key)
    if "value" not in entry:
        return False
    if field is None:
        return entry["value"] is not None
    value = entry["value"]
    return isinstance(value, dict) and value.get(field) is not None


def get_flags(data: ApcModbusData, key: str) -> set[str]:
    """Return decoded bitfield flags."""

    value = get_value(data, key)
    if not isinstance(value, dict):
        return set()
    flags = value.get("flags")
    if not isinstance(flags, list):
        return set()
    return {str(flag) for flag in flags}


def get_common_attributes(data: ApcModbusData, key: str) -> dict[str, Any]:
    """Return common diagnostic attributes for an entity source."""

    entry = get_result(data, key)
    attributes: dict[str, Any] = {}
    if not entry:
        return attributes
    for field in ("pdu", "table", "derived"):
        if field in entry:
            attributes[field] = entry[field]
    value = entry.get("value")
    if isinstance(value, dict):
        if "raw" in value:
            attributes["raw"] = value["raw"]
        if "flags" in value:
            attributes["flags"] = value["flags"]
        if "state" in value:
            attributes["state"] = value["state"]
    return attributes


class ApcModbusEntity(CoordinatorEntity[ApcModbusData], RestoreEntity):
    """Base APC Modbus entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ApcModbusCoordinator, description: Any) -> None:
        """Initialize the entity."""

        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.unique_id or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_name = description.name
        if getattr(description, "entity_category", None) is not None:
            self._attr_entity_category = description.entity_category
        if getattr(description, "icon", None) is not None:
            self._attr_icon = description.icon
        self._restored_state: str | None = None
        self._restored_attributes: Mapping[str, Any] | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the previous entity state when no live data exists yet."""

        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in {STATE_UNKNOWN, STATE_UNAVAILABLE}:
            return
        self._restored_state = last_state.state
        self._restored_attributes = last_state.attributes

    def _using_restored_state(self) -> bool:
        """Return whether the entity should expose restored state."""

        return self.coordinator.data is None and self._restored_state is not None

    def _restore_native_value(self) -> Any:
        """Return a restored native value, parsed when needed."""

        if self._restored_state is None:
            return None

        device_class = getattr(self.entity_description, "device_class", None)
        native_unit = getattr(self.entity_description, "native_unit_of_measurement", None)

        if str(device_class) == "date":
            try:
                return date.fromisoformat(self._restored_state)
            except ValueError:
                return None

        if native_unit is not None:
            try:
                numeric_value = float(self._restored_state)
            except ValueError:
                return None
            return int(numeric_value) if numeric_value.is_integer() else numeric_value

        return self._restored_state

    def _restore_is_on(self) -> bool | None:
        """Return a restored boolean state for binary sensors."""

        if self._restored_state is None:
            return None
        return self._restored_state == "on"

    def _restore_attributes(self) -> Mapping[str, Any] | None:
        """Return restored entity attributes."""

        return self._restored_attributes

    @property
    def available(self) -> bool:
        """Return whether the entity has source data."""

        description = self.entity_description
        return (super().available and description.exists_fn(self.coordinator.data)) or self._using_restored_state()

    @property
    def device_info(self) -> DeviceInfo:
        """Return APC UPS device metadata."""

        config_entry: ConfigEntry = self.coordinator.config_entry
        device = self.coordinator.data.device if self.coordinator.data else None
        model = device.model if device and device.model else FALLBACK_MODEL
        mac_address = get_entry_value(config_entry, CONF_MAC)
        return DeviceInfo(
            connections={
                (dr.CONNECTION_NETWORK_MAC, mac_address)
            }
            if mac_address
            else set(),
            identifiers={(DOMAIN, config_entry.unique_id or config_entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=model,
            name=config_entry.title,
            serial_number=device.serial if device else None,
            sw_version=device.firmware if device else None,
            configuration_url=f"http://{get_entry_value(config_entry, 'host')}",
        )
