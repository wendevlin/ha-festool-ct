"""The Festool CT integration."""

from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME, Platform
from homeassistant.core import HomeAssistant

from .api import FestoolCT
from .coordinator import FestoolCTConfigEntry, FestoolCTCoordinator

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: FestoolCTConfigEntry) -> bool:
    """Set up a Festool CT from a config entry.

    The CT is switched off most of the time, so setup does not wait for it:
    the coordinator connects as soon as the CT advertises.
    """
    address: str = entry.data[CONF_ADDRESS]
    device = FestoolCT(
        address,
        entry.data.get(CONF_NAME) or entry.title,
        bluetooth.async_ble_device_from_address(hass, address, connectable=True),
    )
    coordinator = FestoolCTCoordinator(hass, entry, device)
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(coordinator.async_start())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FestoolCTConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: FestoolCTConfigEntry) -> bool:
    """Migrate old entries (newer major versions are refused by Home Assistant)."""
    if entry.minor_version < 2:
        # 1.1 used the title as advertised name; titles can be renamed.
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_NAME: entry.title}, minor_version=2
        )
    return True
