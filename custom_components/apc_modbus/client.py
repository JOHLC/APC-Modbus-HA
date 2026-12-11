"""Synchronous APC Modbus client helpers."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, timedelta
import logging
import struct
from typing import Any

from homeassistant.util import slugify

try:
    from pymodbus.client import ModbusTcpClient  # type: ignore
except Exception:
    try:
        from pymodbus.client.sync import ModbusTcpClient  # type: ignore
    except Exception:
        ModbusTcpClient = None

MAX_READ = 120
BASE_DATE_2000 = date(2000, 1, 1)

_LOGGER = logging.getLogger(__name__)
_PYMODBUS_LOGGER = logging.getLogger("pymodbus.logging")
_DISCARDED_RESPONSES: ContextVar[list[logging.LogRecord] | None] = ContextVar(
    "apc_modbus_discarded_responses", default=None
)


class _DiscardedResponseFilter(logging.Filter):
    """Defer transaction mismatch logs until an APC read finishes."""

    def filter(self, record: logging.LogRecord) -> bool:
        discarded = _DISCARDED_RESPONSES.get()
        if discarded is None or record.levelno != logging.ERROR:
            return True

        message = record.getMessage()
        if message.startswith("ERROR: request ask for transaction_id=") and message.endswith(
            ", Skipping."
        ):
            discarded.append(record)
            return False
        return True


_PYMODBUS_LOGGER.addFilter(_DiscardedResponseFilter())


class ApcModbusError(Exception):
    """Base APC Modbus error."""


class ApcModbusConnectionError(ApcModbusError):
    """Raised when the UPS connection fails."""


class ApcModbusInvalidResponseError(ApcModbusError):
    """Raised when the UPS responds unexpectedly."""


@dataclass(frozen=True)
class ValidationResult:
    """Validation metadata from the UPS."""

    unique_id: str
    model: str | None
    serial: str | None
    sku: str | None
    firmware: str | None


def published_to_pdu(published: int) -> tuple[int, str]:
    """Convert a published register to a PDU address and table."""

    reg = int(published)
    if 30001 <= reg <= 39999:
        return reg - 30001, "input"
    if 40001 <= reg <= 49999:
        return reg - 40001, "holding"
    return reg, "holding"


def swap_register_bytes(value: int) -> int:
    """Swap bytes within a 16-bit register."""

    return ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)


def decode_numeric_registers(
    regs: list[int],
    value_type: str,
    *,
    swap_words: bool = False,
    swap_bytes: bool = False,
) -> int | float:
    """Decode numeric register values."""

    if not regs:
        raise ValueError("Empty registers")

    normalized_regs = [swap_register_bytes(reg) for reg in regs] if swap_bytes else list(regs)

    if value_type == "uint16":
        return normalized_regs[0]
    if value_type == "int16":
        return struct.unpack(">h", struct.pack(">H", normalized_regs[0]))[0]
    if value_type in {"uint32", "int32", "float32"}:
        if len(normalized_regs) < 2:
            raise ValueError("Need 2 registers for 32-bit value")
        hi, lo = (
            (normalized_regs[1], normalized_regs[0])
            if swap_words
            else (normalized_regs[0], normalized_regs[1])
        )
        if value_type == "uint32":
            return (hi << 16) | lo
        if value_type == "int32":
            return struct.unpack(">i", struct.pack(">HH", hi, lo))[0]
        return struct.unpack(">f", struct.pack(">HH", hi, lo))[0]

    raise ValueError(f"Unknown numeric type '{value_type}'")


def decode_registers(
    regs: list[int],
    value_type: str,
    *,
    scale: float = 1.0,
    swap_words: bool = False,
    swap_bytes: bool = False,
    bits: dict[str, str] | None = None,
    enum_map: dict[str, str] | None = None,
) -> Any:
    """Decode APC register values."""

    if not regs:
        raise ValueError("Empty registers")

    if value_type == "string":
        raw_bytes = b"".join(struct.pack(">H", register) for register in regs)
        try:
            return raw_bytes.decode("ascii", errors="ignore").rstrip("\x00").strip()
        except Exception:
            return raw_bytes.decode("latin1", errors="ignore").rstrip("\x00").strip()

    if value_type == "bitfield":
        raw_type = "uint16" if len(regs) == 1 else "uint32"
        raw = int(
            decode_numeric_registers(
                regs,
                raw_type,
                swap_words=swap_words,
                swap_bytes=swap_bytes,
            )
        )
        active_flags = [
            bit_name
            for bit_index, bit_name in sorted((bits or {}).items(), key=lambda item: int(item[0]))
            if raw & (1 << int(bit_index))
        ]
        return {"raw": raw, "flags": active_flags}

    if value_type == "enum":
        raw_type = "int16" if len(regs) == 1 else "int32"
        raw = int(
            decode_numeric_registers(
                regs,
                raw_type,
                swap_words=swap_words,
                swap_bytes=swap_bytes,
            )
        )
        result: dict[str, Any] = {"raw": raw}
        state = (enum_map or {}).get(str(raw))
        if state is not None:
            result["state"] = state
        return result

    if value_type == "countdown":
        raw_type = "int16" if len(regs) == 1 else "int32"
        raw = int(
            decode_numeric_registers(
                regs,
                raw_type,
                swap_words=swap_words,
                swap_bytes=swap_bytes,
            )
        )
        result: dict[str, Any] = {"raw": raw}
        if raw < 0:
            result["state"] = "NotActive"
        elif raw == 0:
            result["state"] = "CountdownExpired"
        else:
            result["state"] = "SecondsRemaining"
            result["seconds"] = raw
        return result

    if value_type == "efficiency":
        raw = int(
            decode_numeric_registers(
                regs,
                "int16",
                swap_words=swap_words,
                swap_bytes=swap_bytes,
            )
        )
        result: dict[str, Any] = {"raw": raw}
        if raw >= 0:
            result["state"] = "EfficiencyAvailable"
            result["percent"] = raw / 128
        else:
            result["state"] = (enum_map or {}).get(str(raw), "Unknown")
        return result

    if value_type == "days_since_1999":
        raw = int(
            decode_numeric_registers(
                regs,
                "uint16",
                swap_words=swap_words,
                swap_bytes=swap_bytes,
            )
        )
        return {"raw": raw, "date": (BASE_DATE_2000 + timedelta(days=raw)).isoformat()}

    value = decode_numeric_registers(
        regs,
        value_type,
        swap_words=swap_words,
        swap_bytes=swap_bytes,
    )
    return value * float(scale)


def get_result_value(results: dict[str, dict[str, Any]], name: str) -> Any:
    """Return a decoded result value or raise."""

    entry = results.get(name)
    if not entry or "value" not in entry:
        raise ValueError(f"derived source '{name}' has no value")
    return entry["value"]


def format_minutes_duration(total_minutes: float) -> dict[str, float | str]:
    """Return runtime details from minutes."""

    whole_minutes = int(round(float(total_minutes)))
    hours, minutes = divmod(whole_minutes, 60)
    human = f"{hours}h {minutes}m" if hours > 0 else f"{minutes}m"
    return {
        "minutes": float(total_minutes),
        "hours": round(float(total_minutes) / 60, 2),
        "human": human,
    }


def parse_iso_date(value: Any) -> date:
    """Parse an ISO date string."""

    return date.fromisoformat(str(value))


def compute_derived_value(meta: dict[str, Any], results: dict[str, dict[str, Any]]) -> Any:
    """Compute a derived APC value."""

    derive = meta.get("derive") or {}
    kind = derive.get("kind")

    if kind == "extract_field":
        source_value = get_result_value(results, derive["source"])
        if not isinstance(source_value, dict):
            raise ValueError(f"derived source '{derive['source']}' is not an object")
        field_name = derive["field"]
        if field_name not in source_value:
            raise ValueError(f"field '{field_name}' missing from derived source '{derive['source']}'")
        return source_value[field_name]

    if kind == "divide":
        source_value = float(get_result_value(results, derive["source"]))
        divisor = float(derive["divisor"])
        precision = derive.get("precision")
        result = source_value / divisor
        return round(result, int(precision)) if precision is not None else result

    if kind == "percent_of":
        percent_value = float(get_result_value(results, derive["percent"]))
        total_value = float(get_result_value(results, derive["total"]))
        precision = derive.get("precision")
        result = total_value * (percent_value / 100.0)
        return round(result, int(precision)) if precision is not None else result

    if kind == "duration_minutes":
        source_value = float(get_result_value(results, derive["source"]))
        return format_minutes_duration(source_value)

    if kind == "validated_date_field":
        source_value = get_result_value(results, derive["source"])
        if not isinstance(source_value, dict):
            raise ValueError(f"derived source '{derive['source']}' is not an object")
        field_name = derive.get("field", "date")
        if field_name not in source_value:
            raise ValueError(f"field '{field_name}' missing from derived source '{derive['source']}'")
        candidate_date = parse_iso_date(source_value[field_name])
        reference_value = get_result_value(results, derive["reference_source"])
        if not isinstance(reference_value, dict):
            raise ValueError(
                f"reference source '{derive['reference_source']}' is not an object"
            )
        reference_field = derive.get("reference_field", "date")
        if reference_field not in reference_value:
            raise ValueError(
                f"field '{reference_field}' missing from reference source '{derive['reference_source']}'"
            )
        reference_date = parse_iso_date(reference_value[reference_field])
        max_years_after = int(derive.get("max_years_after_reference", 0))
        if candidate_date < reference_date:
            return None
        if candidate_date > reference_date + timedelta(days=max_years_after * 366):
            return None
        return candidate_date.isoformat()

    raise ValueError(f"Unknown derive kind '{kind}'")


def resolve_mapping_target(meta: dict[str, Any]) -> tuple[int, str]:
    """Resolve register address and table."""

    if "pdu" in meta and meta.get("pdu") is not None:
        return int(meta["pdu"]), meta.get("table", "holding")
    if "published" in meta and meta.get("published") is not None:
        pdu, table = published_to_pdu(int(meta["published"]))
        return pdu, meta.get("table", table)
    raise ValueError("no pdu or published address provided")


def build_read_blocks(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build contiguous Modbus read blocks."""

    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for entry in sorted(entries, key=lambda item: (item["table"], item["pdu"])):
        entry_end = entry["pdu"] + entry["count"]
        if (
            current is not None
            and current["table"] == entry["table"]
            and entry_end - current["start"] <= MAX_READ
        ):
            current["end"] = max(current["end"], entry_end)
            current["entries"].append(entry)
            continue
        current = {
            "table": entry["table"],
            "start": entry["pdu"],
            "end": entry_end,
            "entries": [entry],
        }
        blocks.append(current)
    return blocks


def decode_mapping_entry(entry: dict[str, Any], regs: list[int]) -> Any:
    """Decode one mapping entry."""

    return decode_registers(
        regs,
        entry["type"],
        scale=entry.get("scale", 1.0),
        swap_words=entry.get("swap_words", False),
        swap_bytes=entry.get("swap_bytes", False),
        bits=entry.get("bits"),
        enum_map=entry.get("enum"),
    )


def read_registers(
    client: Any,
    addr: int,
    count: int,
    table: str,
    *,
    unit: int,
) -> tuple[list[int] | None, str | None]:
    """Read registers and retry once on a new connection if a mismatch prevents a read."""

    if count <= 0:
        return [], None

    discarded: list[logging.LogRecord] = []
    context = _DISCARDED_RESPONSES.set(discarded)
    registers, error = None, None
    try:
        registers, error = _read_registers(client, addr, count, table, unit=unit)
        if discarded and (error or registers is None or len(registers) != count):
            try:
                client.close()
                if not client.connect():
                    raise ApcModbusConnectionError("unable to reopen connection")
            except Exception as err:
                return None, f"reconnect after transaction mismatch: {err}"
            registers, error = _read_registers(client, addr, count, table, unit=unit)
            if error is None and (registers is None or len(registers) != count):
                return None, "unexpected register count after transaction mismatch"
        return registers, error
    finally:
        _DISCARDED_RESPONSES.reset(context)
        if discarded:
            if error is None and registers is not None and len(registers) == count:
                _LOGGER.debug(
                    "Read %s registers at %d after discarding %d out-of-sequence responses",
                    table,
                    addr,
                    len(discarded),
                )
            else:
                for record in discarded:
                    _PYMODBUS_LOGGER.handle(record)


def _read_registers(
    client: Any,
    addr: int,
    count: int,
    table: str,
    *,
    unit: int,
) -> tuple[list[int] | None, str | None]:
    """Read a register block with PyModbus version compatibility."""

    try:
        if table == "input":
            try:
                response = client.read_input_registers(addr, count=count, device_id=unit)
            except TypeError:
                try:
                    response = client.read_input_registers(addr, count, unit=unit)
                except TypeError:
                    response = client.read_input_registers(addr, count)
        else:
            try:
                response = client.read_holding_registers(addr, count=count, device_id=unit)
            except TypeError:
                try:
                    response = client.read_holding_registers(addr, count, unit=unit)
                except TypeError:
                    response = client.read_holding_registers(addr, count)
    except Exception as err:
        return None, f"exception: {err}"

    if response is None:
        return None, "no response"
    if hasattr(response, "isError") and response.isError():
        return None, f"modbus error: {response}"

    registers = getattr(response, "registers", None)
    if registers is None:
        return None, "no registers in response"

    return registers, None


def read_entry_value(client: Any, entry: dict[str, Any], *, unit: int) -> dict[str, Any]:
    """Read a single mapping entry."""

    regs, error = read_registers(client, entry["pdu"], entry["count"], entry["table"], unit=unit)
    if error:
        return {"error": error, "pdu": entry["pdu"], "table": entry["table"]}
    try:
        value = decode_mapping_entry(entry, regs or [])
        return {"value": value, "pdu": entry["pdu"], "table": entry["table"]}
    except Exception as err:
        return {"error": str(err), "pdu": entry["pdu"], "table": entry["table"]}


def poll_with_mapping(client: Any, mapping: dict[str, dict[str, Any]], *, unit: int) -> dict[str, dict[str, Any]]:
    """Poll all registers in the mapping."""

    results: dict[str, dict[str, Any]] = {}
    deferred: list[tuple[str, dict[str, Any]]] = []
    direct_entries: list[dict[str, Any]] = []

    for name, meta in mapping.items():
        if meta.get("type") == "derived":
            deferred.append((name, meta))
            continue

        pdu, table = resolve_mapping_target(meta)
        direct_entries.append(
            {
                "name": name,
                "pdu": pdu,
                "table": table,
                "count": int(meta.get("count", 1)),
                "type": meta.get("type", "uint16"),
                "scale": float(meta.get("scale", 1.0)),
                "swap_words": bool(meta.get("swap_words", False)),
                "swap_bytes": bool(meta.get("swap_bytes", False)),
                "bits": meta.get("bits"),
                "enum": meta.get("enum"),
            }
        )

    for block in build_read_blocks(direct_entries):
        span = block["end"] - block["start"]
        regs, error = read_registers(client, block["start"], span, block["table"], unit=unit)
        if error or regs is None or len(regs) < span:
            for entry in block["entries"]:
                results[entry["name"]] = read_entry_value(client, entry, unit=unit)
            continue

        for entry in block["entries"]:
            offset = entry["pdu"] - block["start"]
            entry_regs = regs[offset : offset + entry["count"]]
            try:
                value = decode_mapping_entry(entry, entry_regs)
                results[entry["name"]] = {
                    "value": value,
                    "pdu": entry["pdu"],
                    "table": entry["table"],
                }
            except Exception as err:
                results[entry["name"]] = {
                    "error": str(err),
                    "pdu": entry["pdu"],
                    "table": entry["table"],
                }

    for name, meta in deferred:
        try:
            results[name] = {"value": compute_derived_value(meta, results), "derived": True}
        except Exception as err:
            results[name] = {"error": str(err), "derived": True}

    return results


class ApcModbusClient:
    """Small synchronous client for APC Modbus devices."""

    def __init__(self, host: str, port: int, unit_id: int, timeout: int) -> None:
        """Initialize the client."""

        self.host = str(host).strip()
        self.port = int(port)
        self.unit_id = int(unit_id)
        self.timeout = int(timeout)

    def _create_client(self) -> Any:
        """Create a pymodbus client."""

        if ModbusTcpClient is None:
            raise ApcModbusConnectionError("pymodbus client is unavailable")

        return ModbusTcpClient(self.host, port=self.port, timeout=self.timeout)

    def poll(self, mapping: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Poll the UPS."""

        client = self._create_client()
        if not client.connect():
            raise ApcModbusConnectionError(f"Unable to connect to {self.host}:{self.port}")

        try:
            return poll_with_mapping(client, mapping, unit=self.unit_id)
        finally:
            try:
                client.close()
            except Exception:
                _LOGGER.debug("Error closing Modbus client", exc_info=True)

    def validate(self, mapping: dict[str, dict[str, Any]]) -> ValidationResult:
        """Validate connectivity and return device identity."""

        results = self.poll(mapping)
        status = results.get("ups_status_bf", {})
        if "value" not in status:
            raise ApcModbusInvalidResponseError(status.get("error", "UPS status register unavailable"))

        model = self._get_string(results, "model_str")
        serial = self._get_string(results, "serial_str")
        sku = self._get_string(results, "sku_str")
        firmware = self._get_string(results, "firmware_str")

        unique_source = serial or f"{self.host}_{self.port}_{self.unit_id}"
        unique_id = slugify(f"apc_modbus_{unique_source}")
        return ValidationResult(
            unique_id=unique_id,
            model=model,
            serial=serial,
            sku=sku,
            firmware=firmware,
        )

    @staticmethod
    def _get_string(results: dict[str, dict[str, Any]], key: str) -> str | None:
        """Return a trimmed string result."""

        value = results.get(key, {}).get("value")
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value or None
