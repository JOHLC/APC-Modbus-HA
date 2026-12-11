# APC Modbus for Home Assistant

Read UPS telemetry from compatible APC devices over Modbus TCP. The integration exposes sensors and binary sensors for input, output, battery, runtime, and UPS status. It reads registers without sending control commands to the UPS.

## Install

1. In Home Assistant Marketplace, open **Custom repositories** and add `https://github.com/JOHLC/APC-Modbus-HA` with the **Integration** category.
2. Open **APC Modbus** in Marketplace and install it. Restart Home Assistant when prompted.
3. Open **Settings → Devices & services → Add integration** and select **APC Modbus**.

For an existing manual installation, restart Home Assistant after installing the Marketplace copy and continue using the existing integration entries. Each UPS has its own entry.

## Configure

Enable Modbus TCP on the UPS or network management card and enter its address in Home Assistant. The defaults are TCP port `502`, Modbus unit ID `1`, and a polling interval of 30 seconds. Use the port and unit ID configured on the UPS if they differ.

If readings fail, confirm the UPS is reachable from Home Assistant and its firmware exposes the APC Modbus register map. The integration's diagnostics are available from the integration entry in **Devices & services**.

If the UPS sends an old transaction ID, PyModbus discards that response. APC Modbus logs the mismatch at debug level if a complete response arrives. If the read fails after a mismatch, it retries once on a fresh TCP connection and keeps the errors visible if the retry fails.

## Issues

Include the UPS model, firmware, Home Assistant version, integration version, and relevant log lines. Use the [issue tracker](https://github.com/JOHLC/APC-Modbus-HA/issues).
