"""Button platform: identify."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.components.button.const import ButtonDeviceClass
from homeassistant.const import EntityCategory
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
    """Set up the identify button."""
    async_add_entities([FestoolCTIdentifyButton(entry.runtime_data, "identify")])


class FestoolCTIdentifyButton(FestoolCTEntity, ButtonEntity):
    """Lights the Bluetooth LED of the CT for a few seconds."""

    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.CONFIG

    @override
    async def async_press(self) -> None:
        """Identify the CT."""
        await self._async_command(self.coordinator.device.identify())
