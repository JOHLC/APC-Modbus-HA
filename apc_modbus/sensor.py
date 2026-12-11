"""Sensor platform for APC Modbus."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any, Callable

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    PERCENTAGE,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from .const import DOMAIN
from .entity import ApcModbusEntity, get_common_attributes, get_flags, get_value, has_value
from .models import ApcModbusData

_LOGGER = logging.getLogger(__name__)

_LAST_BATTERY_TRANSFER_LOOKBACK_DAYS = 365
_LAST_BATTERY_TRANSFER_CAUSES = frozenset(
    {
        "HighInputVoltage",
        "LowInputVoltage",
        "DistortedInput",
        "RapidChangeOfInputVoltage",
        "HighInputFrequency",
        "LowInputFrequency",
        "FreqAndOrPhaseDifference",
        "InputPhaseDeltaOutOfRange",
        "InputNeutralNotConnected",
        "ATSTransfer",
    }
)


def _normalize_cause_token(value: str) -> str:
    """Normalize a cause token for comparisons."""

    return re.sub(r"[^a-z0-9]", "", value.lower())


def _is_last_battery_transfer_cause(value: str) -> bool:
    """Return whether a status change cause represents a battery transfer."""

    return _normalize_cause_token(value) in {
        _normalize_cause_token(cause) for cause in _LAST_BATTERY_TRANSFER_CAUSES
    }


@dataclass(frozen=True, kw_only=True)
class ApcModbusSensorDescription(SensorEntityDescription):
    """APC Modbus sensor description."""

    value_fn: Callable[[ApcModbusData], StateType | date | None]
    exists_fn: Callable[[ApcModbusData], bool]
    attributes_fn: Callable[[ApcModbusData], Mapping[str, Any]] = lambda _data: {}


def _date_value(data: ApcModbusData, key: str) -> date | None:
    """Return a date from an ISO string."""

    value = get_value(data, key)
    if not value:
        return None
    return date.fromisoformat(str(value))


def _humanize_enum_label(value: str) -> str:
    """Convert APC enum tokens into readable labels."""

    label = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    label = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", label)
    return (
        label.replace("And Or", "and/or")
        .replace("UI", "UI")
        .replace("AC", "AC")
        .replace("EPO", "EPO")
        .replace("ATS", "ATS")
    )


def _status_change_cause_value(data: ApcModbusData) -> StateType | date | None:
    """Return a readable UPS status change cause."""

    state = get_value(data, "ups_status_change_cause", "state")
    if isinstance(state, str):
        return _humanize_enum_label(state)
    return get_value(data, "ups_status_change_cause", "raw")


def _self_test_result_value(data: ApcModbusData) -> StateType | date | None:
    """Return a readable APC battery self-test status."""

    flags = get_flags(data, "replace_battery_test_status_bf")
    priority = (
        "InProgress",
        "Pending",
        "Passed",
        "Failed",
        "Refused",
        "Aborted",
        "InvalidState",
        "InternalFault",
        "StateOfChargeNotAcceptable",
    )
    for flag in priority:
        if flag in flags:
            return _humanize_enum_label(flag)
    raw = get_value(data, "replace_battery_test_status_bf", "raw")
    if raw == 0:
        return "Idle"
    return None


def _bypass_frequency_value(data: ApcModbusData) -> StateType | date | None:
    """Return bypass frequency, including zero when bypass is inactive."""

    return get_value(data, "bypass_frequency_hz")


def _bypass_frequency_attributes(data: ApcModbusData) -> Mapping[str, Any]:
    """Return contextual attributes for bypass frequency."""

    return {
        **get_common_attributes(data, "bypass_frequency_hz"),
        "measurement_source": "bypass",
        "ups_status_flags": sorted(get_flags(data, "ups_status_bf")),
        "input_status_flags": sorted(get_flags(data, "input_status_bf")),
    }


def _output_efficiency_value(data: ApcModbusData) -> StateType | date | None:
    """Return numeric output efficiency when APC reports it."""

    percent = get_value(data, "efficiency_code", "percent")
    if percent is None:
        return _output_efficiency_status_value(data)
    return round(float(percent), 2)


def _output_efficiency_status_value(data: ApcModbusData) -> StateType | date | None:
    """Return a readable APC output efficiency status."""

    state = get_value(data, "efficiency_code", "state")
    if isinstance(state, str):
        if state == "EfficiencyAvailable":
            return "Available"
        return _humanize_enum_label(state)
    return None


LAST_BATTERY_TRANSFER_SENSOR = ApcModbusSensorDescription(
    key="last_battery_transfer",
    name="Last Battery Transfer",
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda _data: None,
    exists_fn=lambda data: has_value(data, "ups_status_change_cause"),
    attributes_fn=lambda data: get_common_attributes(data, "ups_status_change_cause"),
)


SENSORS: tuple[ApcModbusSensorDescription, ...] = (
    ApcModbusSensorDescription(
        key="input_voltage",
        name="Input Voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        value_fn=lambda data: get_value(data, "input_voltage_v"),
        exists_fn=lambda data: has_value(data, "input_voltage_v"),
        attributes_fn=lambda data: {
            **get_common_attributes(data, "input_voltage_v"),
            "input_status_flags": sorted(get_value(data, "input_status_bf", "flags") or []),
        },
    ),
    ApcModbusSensorDescription(
        key="bypass_frequency",
        name="Bypass Frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        value_fn=_bypass_frequency_value,
        exists_fn=lambda data: has_value(data, "bypass_frequency_hz"),
        attributes_fn=_bypass_frequency_attributes,
    ),
    ApcModbusSensorDescription(
        key="output_voltage",
        name="Output Voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        value_fn=lambda data: get_value(data, "output_voltage_v"),
        exists_fn=lambda data: has_value(data, "output_voltage_v"),
        attributes_fn=lambda data: get_common_attributes(data, "output_voltage_v"),
    ),
    ApcModbusSensorDescription(
        key="output_current",
        name="Output Current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        value_fn=lambda data: get_value(data, "output_current_a"),
        exists_fn=lambda data: has_value(data, "output_current_a"),
        attributes_fn=lambda data: get_common_attributes(data, "output_current_a"),
    ),
    ApcModbusSensorDescription(
        key="output_frequency",
        name="Output Frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        value_fn=lambda data: get_value(data, "output_frequency_hz"),
        exists_fn=lambda data: has_value(data, "output_frequency_hz"),
        attributes_fn=lambda data: get_common_attributes(data, "output_frequency_hz"),
    ),
    ApcModbusSensorDescription(
        key="load",
        name="Load",
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda data: get_value(data, "load_pct"),
        exists_fn=lambda data: has_value(data, "load_pct"),
        attributes_fn=lambda data: get_common_attributes(data, "load_pct"),
    ),
    ApcModbusSensorDescription(
        key="real_load",
        name="Real Load",
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: get_value(data, "real_load_pct"),
        exists_fn=lambda data: has_value(data, "real_load_pct"),
        attributes_fn=lambda data: get_common_attributes(data, "real_load_pct"),
    ),
    ApcModbusSensorDescription(
        key="battery_charge",
        name="Battery Charge",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        value_fn=lambda data: get_value(data, "battery_charge_pct"),
        exists_fn=lambda data: has_value(data, "battery_charge_pct"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_charge_pct"),
    ),
    ApcModbusSensorDescription(
        key="battery_voltage",
        name="Battery Voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        value_fn=lambda data: get_value(data, "battery_voltage_v"),
        exists_fn=lambda data: has_value(data, "battery_voltage_v"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_voltage_v"),
    ),
    ApcModbusSensorDescription(
        key="battery_temperature",
        name="Battery Temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        value_fn=lambda data: get_value(data, "battery_temperature_c"),
        exists_fn=lambda data: has_value(data, "battery_temperature_c"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_temperature_c"),
    ),
    ApcModbusSensorDescription(
        key="runtime_remaining",
        name="Runtime Remaining",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda data: get_value(data, "runtime_remaining", "minutes"),
        exists_fn=lambda data: has_value(data, "runtime_remaining", "minutes"),
        attributes_fn=lambda data: {
            **get_common_attributes(data, "runtime_remaining"),
            "hours": get_value(data, "runtime_remaining", "hours"),
            "human_readable": get_value(data, "runtime_remaining", "human"),
        },
    ),
    ApcModbusSensorDescription(
        key="estimated_real_power",
        name="Estimated Real Power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        value_fn=lambda data: get_value(data, "output_real_power_w_estimate"),
        exists_fn=lambda data: has_value(data, "output_real_power_w_estimate"),
        attributes_fn=lambda data: get_common_attributes(data, "output_real_power_w_estimate"),
    ),
    ApcModbusSensorDescription(
        key="estimated_apparent_power",
        name="Estimated Apparent Power",
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        value_fn=lambda data: get_value(data, "output_apparent_power_va_estimate"),
        exists_fn=lambda data: has_value(data, "output_apparent_power_va_estimate"),
        attributes_fn=lambda data: get_common_attributes(data, "output_apparent_power_va_estimate"),
    ),
    ApcModbusSensorDescription(
        key="output_energy",
        name="Output Energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: get_value(data, "output_energy_kwh"),
        exists_fn=lambda data: has_value(data, "output_energy_kwh"),
        attributes_fn=lambda data: get_common_attributes(data, "output_energy_kwh"),
    ),
    ApcModbusSensorDescription(
        key="status_change_cause",
        name="Status Change Cause",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_status_change_cause_value,
        exists_fn=lambda data: has_value(data, "ups_status_change_cause"),
        attributes_fn=lambda data: get_common_attributes(data, "ups_status_change_cause"),
    ),
    ApcModbusSensorDescription(
        key="self_test_result",
        name="Self Test Result",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_self_test_result_value,
        exists_fn=lambda data: has_value(data, "replace_battery_test_status_bf"),
        attributes_fn=lambda data: get_common_attributes(data, "replace_battery_test_status_bf"),
    ),
    ApcModbusSensorDescription(
        key="output_efficiency",
        name="Output Efficiency",
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_output_efficiency_value,
        exists_fn=lambda data: has_value(data, "efficiency_code"),
        attributes_fn=lambda data: {
            **get_common_attributes(data, "efficiency_code"),
            "percent": get_value(data, "efficiency_code", "percent"),
            "availability_reason": _output_efficiency_status_value(data),
            "measurement_source": "apc_efficiency_code",
        },
    ),
    ApcModbusSensorDescription(
        key="battery_install_date",
        name="Battery Install Date",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _date_value(data, "battery_install_date"),
        exists_fn=lambda data: has_value(data, "battery_install_date"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_install_date_days_since_1999"),
    ),
    ApcModbusSensorDescription(
        key="battery_replacement_date",
        name="Battery Replacement Date",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _date_value(data, "battery_theoretical_replacement_date_reported"),
        exists_fn=lambda data: has_value(data, "battery_theoretical_replacement_date_reported"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_theoretical_replacement_date_days_since_1999"),
    ),
    ApcModbusSensorDescription(
        key="manufacture_date",
        name="Manufacture Date",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _date_value(data, "manufacture_date"),
        exists_fn=lambda data: has_value(data, "manufacture_date"),
        attributes_fn=lambda data: get_common_attributes(data, "manufacture_date_days_since_1999"),
    ),
    ApcModbusSensorDescription(
        key="model",
        name="Model",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.device.model,
        exists_fn=lambda data: bool(data.device.model),
    ),
    ApcModbusSensorDescription(
        key="sku",
        name="SKU",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.device.sku,
        exists_fn=lambda data: bool(data.device.sku),
    ),
    ApcModbusSensorDescription(
        key="serial",
        name="Serial",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.device.serial,
        exists_fn=lambda data: bool(data.device.serial),
    ),
    ApcModbusSensorDescription(
        key="battery_internal_sku",
        name="Battery Internal SKU",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: get_value(data, "battery_sku_str"),
        exists_fn=lambda data: has_value(data, "battery_sku_str"),
        attributes_fn=lambda data: get_common_attributes(data, "battery_sku_str"),
    ),
    ApcModbusSensorDescription(
        key="firmware",
        name="Firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.device.firmware,
        exists_fn=lambda data: bool(data.device.firmware),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up APC Modbus sensors."""

    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities: list[SensorEntity] = [
        ApcModbusSensor(coordinator, description) for description in SENSORS
    ]
    entities.append(ApcModbusLastBatteryTransferSensor(coordinator))
    async_add_entities(entities)


class ApcModbusSensor(ApcModbusEntity, SensorEntity):
    """APC Modbus sensor entity."""

    entity_description: ApcModbusSensorDescription

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the native unit for sensors that can become textual."""

        if self.entity_description.key == "output_efficiency":
            value = self.native_value
            if isinstance(value, str):
                return None
        return super().native_unit_of_measurement

    @property
    def native_value(self) -> StateType | date | None:
        """Return the current sensor value."""

        if self._using_restored_state():
            return self._restore_native_value()
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return extra attributes."""

        if self._using_restored_state():
            return self._restore_attributes()
        attributes = dict(self.entity_description.attributes_fn(self.coordinator.data))
        return attributes or None


class ApcModbusLastBatteryTransferSensor(ApcModbusEntity, SensorEntity):
    """Track the last APC battery transfer reason from status change history."""

    entity_description = LAST_BATTERY_TRANSFER_SENSOR

    def __init__(self, coordinator: Any) -> None:
        """Initialize the last battery transfer sensor."""

        super().__init__(coordinator, LAST_BATTERY_TRANSFER_SENSOR)
        self._last_transfer_value: str | None = None
        self._last_transfer_source: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore and seed the last battery transfer state."""

        await super().async_added_to_hass()
        restored_value = self._restore_native_value()
        if isinstance(restored_value, str):
            self._last_transfer_value = restored_value
        await self._async_seed_from_history()
        self._update_from_live_data()

    async def _async_seed_from_history(self) -> None:
        """Load the last recorded transfer cause from recorder history."""

        if self._last_transfer_value is not None:
            return

        source_entity_id = self._status_change_cause_entity_id()
        if source_entity_id is None:
            self._last_transfer_value = "None"
            return

        start_time = datetime.now(timezone.utc) - timedelta(days=_LAST_BATTERY_TRANSFER_LOOKBACK_DAYS)

        try:
            history = await get_instance(self.hass).async_add_executor_job(
                lambda: get_significant_states(
                    hass=self.hass,
                    start_time=start_time,
                    entity_ids=[source_entity_id],
                    include_start_time_state=False,
                    significant_changes_only=False,
                )
            )
        except Exception as err:
            _LOGGER.debug("Unable to seed last battery transfer from history: %s", err)
            self._last_transfer_value = "None"
            return

        for state in reversed(history.get(source_entity_id, [])):
            if _is_last_battery_transfer_cause(state.state):
                self._last_transfer_value = _humanize_enum_label(state.state.replace(" ", ""))
                self._last_transfer_source = state.state
                return

        self._last_transfer_value = "None"

    def _status_change_cause_entity_id(self) -> str | None:
        """Return the entity id for the live status change cause sensor."""

        unique_prefix = self.coordinator.config_entry.unique_id or self.coordinator.config_entry.entry_id
        registry = er.async_get(self.hass)
        return registry.async_get_entity_id("sensor", DOMAIN, f"{unique_prefix}_status_change_cause")

    def _update_from_live_data(self) -> None:
        """Update the cached transfer value from live APC data when applicable."""

        state = get_value(self.coordinator.data, "ups_status_change_cause", "state")
        if isinstance(state, str) and _is_last_battery_transfer_cause(state):
            self._last_transfer_value = _humanize_enum_label(state)
            self._last_transfer_source = state
        elif self._last_transfer_value is None:
            self._last_transfer_value = "None"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated APC coordinator data."""

        self._update_from_live_data()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> StateType | date | None:
        """Return the cached last battery transfer cause."""

        return self._last_transfer_value

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return extra attributes for the last battery transfer sensor."""

        if self.coordinator.data is None:
            return self._restore_attributes()

        attributes = dict(self.entity_description.attributes_fn(self.coordinator.data))
        attributes["measurement_source"] = "ups_status_change_cause_history"
        if self._last_transfer_source is not None:
            attributes["source_state"] = self._last_transfer_source
        return attributes or None
