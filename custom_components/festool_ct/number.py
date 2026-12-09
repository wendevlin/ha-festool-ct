"""Number platform: suction power."""

from __future__ import annotations

from typing import override

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.const import SUCTION_MAX, SUCTION_MIN
from .coordinator import FestoolCTConfigEntry
from .entity import FestoolCTEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FestoolCTConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the suction number."""
    async_add_entities([FestoolCTSuction(entry.runtime_data, "suction")])


class FestoolCTSuction(FestoolCTEntity, NumberEntity):
    """Suction power in percent."""

    _attr_translation_key = "suction"
    _attr_native_min_value = SUCTION_MIN
    _attr_native_max_value = SUCTION_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    @property
    @override
    def native_value(self) -> int | None:
        """Return the suction power."""
        return self.coordinator.data.state.suction

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Set the suction power."""
        await self._async_command(self.coordinator.device.set_suction(round(value)))
