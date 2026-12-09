"""Tests for diagnostics."""

from bleak.exc import BleakError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant

from . import setup_integration
from .fake_ct import FakeCT


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Diagnostics include state, messages and telemetry."""
    await setup_integration(hass, mock_config_entry)
    result = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )
    assert result["entry"]["title"] == "**REDACTED**"
    assert result["entry"]["data"] == {
        "address": "**REDACTED**",
        "name": "**REDACTED**",
    }
    assert "12345678" not in str(result)
    assert result["cordless"] is True
    assert result["data"] == {
        "connected": True,
        "state": {"power": 3, "suction": 33},
        "battery_levels": [85, 87],
    }
    assert set(result["telemetry"]) == {
        "firmware_main",
        "firmware_ble",
        "telemetry",
        "settings",
        "water_level",
        "faults",
    }
    assert result["telemetry"]["faults"] == {
        "kind": "response",
        "route": "0x14",
        "req_id": 7,
        "fields": {"34": ""},
    }
    assert result["last_messages"][0]["fields"] == {
        "21": "08032202 0821".replace(" ", "")
    }
    assert result["service_info"] == {
        "rssi": -60,
        "connectable": True,
        "manufacturer_data": {"1103": "06010200002100005557"},
        "service_data": {
            "0000fe39-0000-1000-8000-00805f9b34fb": "077efc9e00b8f165020500020e65"
        },
        "service_uuids": [],
    }


async def test_diagnostics_errors(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Telemetry errors do not break diagnostics; nothing is queried offline."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.write_error = BleakError("gone")
    result = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )
    assert result["telemetry"]["faults"] == "error: gone"

    fake_ct.connect_error = BleakError("off")
    fake_ct.drop_link()
    await hass.async_block_till_done()
    result = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )
    assert result["telemetry"] == {}
    assert result["data"]["connected"] is False
