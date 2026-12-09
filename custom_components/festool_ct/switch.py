"""Switch platform: motor on/off."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FestoolCTConfigEntry
from .entity import FestoolCTEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FestoolCTConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([FestoolCTSwitch(entry.runtime_data, "power")])


class FestoolCTSwitch(FestoolCTEntity, SwitchEntity):
    """Switches the extractor motor."""

    _attr_name = None
    _attr_translation_key = "power"

    @property
    @override
    def is_on(self) -> bool | None:
        """Return True if the motor runs."""
        return self.coordinator.data.state.is_on

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the motor."""
        await self._async_command(self.coordinator.device.set_power(True))

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the motor."""
        await self._async_command(self.coordinator.device.set_power(False))
