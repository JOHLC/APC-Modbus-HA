"""Exercise the APC config entry lifecycle without connecting to a UPS."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components import apc_modbus


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def test_config_flow_uses_manifest_polling_class(self):
        from custom_components.apc_modbus.config_flow import ApcModbusConfigFlow

        self.assertNotIn("CONNECTION_CLASS", vars(ApcModbusConfigFlow))

    async def test_setup_failed_unload_and_retry(self):
        hass = Mock(data={}, config_entries=AsyncMock())
        entry = Mock(entry_id="ups", unique_id="test-ups")
        coordinator = AsyncMock()
        with (
            patch.object(apc_modbus, "ApcModbusCoordinator", return_value=coordinator),
            patch.object(apc_modbus.er, "async_get") as registry,
        ):
            registry.return_value.async_get_entity_id.return_value = None
            self.assertTrue(await apc_modbus.async_setup_entry(hass, entry))
        coordinator.async_refresh.assert_awaited_once()
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry, apc_modbus.PLATFORMS)
        hass.config_entries.async_unload_platforms.side_effect = [False, True]
        self.assertFalse(await apc_modbus.async_unload_entry(hass, entry))
        self.assertIs(hass.data[apc_modbus.DOMAIN][entry.entry_id], coordinator)
        self.assertTrue(await apc_modbus.async_unload_entry(hass, entry))
        self.assertNotIn(entry.entry_id, hass.data[apc_modbus.DOMAIN])
