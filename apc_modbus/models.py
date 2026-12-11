"""Shared models for the APC Modbus integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ApcModbusDeviceDetails:
    """Stable device details gathered from the UPS."""

    model: str | None
    sku: str | None
    serial: str | None
    firmware: str | None


@dataclass(frozen=True)
class ApcModbusData:
    """Coordinator payload."""

    device: ApcModbusDeviceDetails
    results: dict[str, dict[str, Any]]
