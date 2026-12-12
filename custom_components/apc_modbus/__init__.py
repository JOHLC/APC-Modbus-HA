"""The APC Modbus integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, PLATFORMS
from .coordinator import ApcModbusCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _remove_obsolete_entities(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Remove stale APC Modbus entities that are no longer exposed."""

    entity_registry = er.async_get(hass)
    unique_prefix = config_entry.unique_id or config_entry.entry_id
    obsolete_unique_ids = (
        f"{unique_prefix}_output_efficiency_status",
        f"{unique_prefix}_input_frequency",
    )

    for unique_id in obsolete_unique_ids:
        entity_id = entity_registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        if entity_id is not None:
            entity_registry.async_remove(entity_id)


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Set up APC Modbus from a config entry."""

    _remove_obsolete_entities(hass, config_entry)
    coordinator = ApcModbusCoordinator(hass, config_entry)
    hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = coordinator
    await coordinator.async_refresh()
    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    config_entry.async_on_unload(config_entry.add_update_listener(async_reload_entry))
    return True


async def async_reload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Reload APC Modbus config entry."""

    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Unload APC Modbus config entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(config_entry.entry_id)
    return unload_ok
