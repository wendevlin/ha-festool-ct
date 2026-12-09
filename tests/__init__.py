"""Tests for the Festool CT integration."""

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from .conftest import CT_SERVICE_INFO, inject


async def setup_integration(
    hass: HomeAssistant, entry: MockConfigEntry, *, advertise: bool = True
) -> None:
    """Set up the integration, the CT advertises first."""
    entry.add_to_hass(hass)
    if advertise:
        inject(hass, CT_SERVICE_INFO)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
