"""Binary sensor platform for APC Modbus."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ApcModbusEntity, get_common_attributes, get_flags
from .models import ApcModbusData


@dataclass(frozen=True, kw_only=True)
class ApcModbusBinarySensorDescription(BinarySensorEntityDescription):
    """APC Modbus binary sensor description."""

    is_on_fn: Callable[[ApcModbusData], bool]
    exists_fn: Callable[[ApcModbusData], bool]
    attributes_fn: Callable[[ApcModbusData], Mapping[str, Any]] = lambda _data: {}


def _flag_exists(source_key: str) -> Callable[[ApcModbusData], bool]:
    """Return a function checking whether a bitfield exists."""

    return lambda data: bool(get_flags(data, source_key)) or bool(
        data.results.get(source_key, {}).get("value")
    )


def _flag_is_on(source_key: str, flag: str) -> Callable[[ApcModbusData], bool]:
    """Return a function checking whether a flag is active."""

    return lambda data: flag in get_flags(data, source_key)


def _flag_attributes(source_key: str) -> Callable[[ApcModbusData], Mapping[str, Any]]:
    """Return source attributes for a bitfield entity."""

    return lambda data: get_common_attributes(data, source_key)


def _bitfield_has_any_flag(source_key: str) -> Callable[[ApcModbusData], bool]:
    """Return a function checking whether any mapped fault flag is active."""

    return lambda data: bool(get_flags(data, source_key))


BINARY_SENSORS: tuple[ApcModbusBinarySensorDescription, ...] = (
    ApcModbusBinarySensorDescription(
        key="online",
        name="Online",
        icon="mdi:power-plug-battery",
        is_on_fn=_flag_is_on("ups_status_bf", "StateOnline"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="on_battery",
        name="On Battery",
        icon="mdi:battery-alert",
        is_on_fn=_flag_is_on("ups_status_bf", "StateOnBattery"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="fault",
        name="Fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=_flag_is_on("ups_status_bf", "Fault"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="input_bad",
        name="Input Bad",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=_flag_is_on("ups_status_bf", "InputBad"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="overload",
        name="Overload",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=_flag_is_on("ups_status_bf", "OverloadState"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="maintenance_mode",
        name="Maintenance Mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:tools",
        is_on_fn=_flag_is_on("ups_status_bf", "MaintenanceMode"),
        exists_fn=_flag_exists("ups_status_bf"),
        attributes_fn=_flag_attributes("ups_status_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="battery_needs_replacement",
        name="Battery Needs Replacement",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda data: (
            "NeedsReplacement" in get_flags(data, "battery_system_error_bf")
            or "LifeTimeNearEnd" in get_flags(data, "battery_lifetime_status_bf")
            or "LifeTimeExceeded" in get_flags(data, "battery_lifetime_status_bf")
        ),
        exists_fn=lambda data: bool(data.results.get("battery_system_error_bf")) or bool(
            data.results.get("battery_lifetime_status_bf")
        ),
        attributes_fn=lambda data: {
            "battery_system_flags": sorted(get_flags(data, "battery_system_error_bf")),
            "battery_lifetime_flags": sorted(get_flags(data, "battery_lifetime_status_bf")),
        },
    ),
    ApcModbusBinarySensorDescription(
        key="general_error",
        name="General Error",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=_bitfield_has_any_flag("general_error_bf"),
        exists_fn=_flag_exists("general_error_bf"),
        attributes_fn=_flag_attributes("general_error_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="power_system_fault",
        name="Power System Fault",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=_bitfield_has_any_flag("power_system_error_bf"),
        exists_fn=_flag_exists("power_system_error_bf"),
        attributes_fn=_flag_attributes("power_system_error_bf"),
    ),
    ApcModbusBinarySensorDescription(
        key="main_outlet_on",
        name="Main Outlet On",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:power-socket-us",
        is_on_fn=_flag_is_on("mog_outlet_status_bf", "StateOn"),
        exists_fn=_flag_exists("mog_outlet_status_bf"),
        attributes_fn=_flag_attributes("mog_outlet_status_bf"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up APC Modbus binary sensors."""

    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        ApcModbusBinarySensor(coordinator, description) for description in BINARY_SENSORS
    )


class ApcModbusBinarySensor(ApcModbusEntity, BinarySensorEntity):
    """APC Modbus binary sensor entity."""

    entity_description: ApcModbusBinarySensorDescription

    @property
    def is_on(self) -> bool:
        """Return whether the binary sensor is active."""

        if self._using_restored_state():
            return bool(self._restore_is_on())
        return self.entity_description.is_on_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return extra attributes."""

        if self._using_restored_state():
            return self._restore_attributes()
        attributes = dict(self.entity_description.attributes_fn(self.coordinator.data))
        return attributes or None
