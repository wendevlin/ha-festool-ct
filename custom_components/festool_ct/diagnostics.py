"""Diagnostics for the Festool CT integration.

Besides the state this asks the CT for the telemetry blocks other tools poll
(firmware, settings, telemetry, faults, water level), with a short timeout each
because these queries are not verified on every model. Their meaning is only
partly known, so the raw fields are included to help decode e.g. the battery
levels of cordless models.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant

from .api import FestoolError
from .api.const import ROUTE_APP_TO_BLE, ROUTE_APP_TO_MAIN
from .api.protocol import (
    FIELD_FAULTS,
    FIELD_FIRMWARE,
    FIELD_SETTINGS,
    FIELD_TELEMETRY,
    FIELD_WATER_LEVEL,
    TOP_RESPONSE,
    Message,
)
from .coordinator import FestoolCTConfigEntry

TO_REDACT = {CONF_ADDRESS, CONF_NAME}
TELEMETRY_TIMEOUT = 1.0

# (label, field, body, route) of the telemetry requests.
TELEMETRY_QUERIES: tuple[tuple[str, int, bytes, int], ...] = (
    ("firmware_main", FIELD_FIRMWARE, b"", ROUTE_APP_TO_MAIN),
    ("firmware_ble", FIELD_FIRMWARE, b"", ROUTE_APP_TO_BLE),
    ("telemetry", FIELD_TELEMETRY, bytes.fromhex("0a007200"), ROUTE_APP_TO_MAIN),
    ("settings", FIELD_SETTINGS, b"", ROUTE_APP_TO_MAIN),
    ("water_level", FIELD_WATER_LEVEL, b"", ROUTE_APP_TO_MAIN),
    ("faults", FIELD_FAULTS, b"", ROUTE_APP_TO_MAIN),
)


def _message(message: Message) -> dict[str, Any]:
    return {
        "kind": "response" if message.kind == TOP_RESPONSE else "event",
        "route": f"{message.route:#04x}",
        "req_id": message.req_id,
        "fields": {
            str(number): value.hex() if isinstance(value, bytes) else value
            for number, value in message.fields.items()
        },
    }


def _service_info(service_info: BluetoothServiceInfoBleak) -> dict[str, Any]:
    """Return the advertisement without name, address and source."""
    return {
        "rssi": service_info.rssi,
        "connectable": service_info.connectable,
        "manufacturer_data": {
            str(company): data.hex()
            for company, data in service_info.manufacturer_data.items()
        },
        "service_data": {
            uuid: data.hex() for uuid, data in service_info.service_data.items()
        },
        "service_uuids": service_info.service_uuids,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FestoolCTConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    device = coordinator.device

    telemetry: dict[str, Any] = {}
    if device.is_connected:
        for label, field, body, route in TELEMETRY_QUERIES:
            try:
                telemetry[label] = _message(
                    await device.request(field, body, route, TELEMETRY_TIMEOUT)
                )
            except FestoolError as err:
                telemetry[label] = f"error: {err}"

    service_info = bluetooth.async_last_service_info(
        hass, device.address, connectable=True
    )
    return {
        "entry": {
            "title": REDACTED,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "cordless": coordinator.cordless,
        "last_update_success": coordinator.last_update_success,
        "data": asdict(coordinator.data),
        "last_messages": [_message(message) for message in device.last_messages],
        "telemetry": telemetry,
        "service_info": _service_info(service_info) if service_info else None,
    }
