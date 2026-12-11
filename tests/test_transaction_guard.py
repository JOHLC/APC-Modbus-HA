"""Exercise the APC transaction guard with PyModbus and a local Modbus peer."""

import importlib.util
import logging
from pathlib import Path
import socketserver
import struct
import sys
from threading import Thread
import types
import unittest
from unittest.mock import patch

from pymodbus.client import ModbusTcpClient


def load_apc_client():
    """Load the driver without starting Home Assistant."""
    path = Path(__file__).resolve().parents[1] / "custom_components" / "apc_modbus" / "client.py"
    spec = importlib.util.spec_from_file_location("apc_modbus_guard_test_client", path)
    module = importlib.util.module_from_spec(spec)
    ha_util = types.ModuleType("homeassistant.util")
    ha_util.slugify = lambda value: value
    modules = {spec.name: module, "homeassistant.util": ha_util}
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


apc_client = load_apc_client()


class ModbusHandler(socketserver.StreamRequestHandler):
    def handle(self):
        """Send the scripted responses with valid framing and specified transaction IDs."""
        while len(header := self.rfile.read(7)) == 7:
            transaction, _, length, unit = struct.unpack(">HHHB", header)
            function, _, count = struct.unpack(">BHH", self.rfile.read(length - 1))
            self.server.requests.append((self.client_address[1], count))
            for transaction_offset, value in next(self.server.responses):
                self.wfile.write(struct.pack(
                    ">HHHBBBH", transaction + transaction_offset, 0, 5, unit, function, 2, value
                ))


class TransactionGuardTest(unittest.TestCase):
    def start_server(self, responses):
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), ModbusHandler)
        server.responses = iter(responses)
        server.requests = []
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = ModbusTcpClient("127.0.0.1", port=server.server_address[1], timeout=0.2, retries=0)
        self.addCleanup(client.close)
        return server, client

    def test_stale_response_followed_by_matching_response(self):
        server, client = self.start_server([[(0, 115)], [(-1, 999), (0, 121)]])
        with self.assertNoLogs("pymodbus.logging", level="ERROR"):
            self.assertEqual(apc_client.read_registers(client, 0, 1, "holding", unit=1), ([115], None))
            self.assertEqual(apc_client.read_registers(client, 1, 1, "holding", unit=1), ([121], None))
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(server.requests[0][0], server.requests[1][0])

    def test_stale_response_without_match_reconnects_once(self):
        server, client = self.start_server([[(1, 999)], [(0, 122)]])
        with self.assertLogs("pymodbus.logging", level="ERROR") as logs:
            result = apc_client.read_registers(client, 0, 1, "holding", unit=1)
        self.assertEqual(result, ([122], None))
        self.assertEqual(len(server.requests), 2)
        self.assertNotEqual(server.requests[0][0], server.requests[1][0])
        self.assertTrue(all("transaction_id=" not in message for message in logs.output))

    def test_unrecovered_mismatch_remains_visible(self):
        server, client = self.start_server([[(1, 999)], [(1, 999)]])
        with self.assertLogs("pymodbus.logging", level="ERROR") as logs:
            result = apc_client.read_registers(client, 0, 1, "holding", unit=1)
        self.assertIsNone(result[0])
        self.assertIsNotNone(result[1])
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(sum("transaction_id=" in message for message in logs.output), 2)

    def test_non_apc_log_keeps_its_original_level(self):
        logger = logging.getLogger("pymodbus.logging")
        message = "ERROR: request ask for transaction_id=2 but got id=1, Skipping."
        with self.assertLogs(logger, level="ERROR") as logs:
            logger.error(message)
        self.assertEqual(logs.records[0].getMessage(), message)
