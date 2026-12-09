"""Sensor platform: battery levels of cordless CTs."""

from __future__ import annotations

from decimal import Decimal
from typing import override

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FestoolCTConfigEntry, FestoolCTCoordinator
from .entity import FestoolCTEntity

# Read only, the coordinator pushes all updates.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FestoolCTConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the battery sensors (cordless models only)."""
    coordinator = entry.runtime_data
    if coordinator.cordless:
        async_add_entities(
            FestoolCTBatterySensor(coordinator, index) for index in (0, 1)
        )


class FestoolCTBatterySensor(FestoolCTEntity, RestoreSensor):
    """State of charge of one of the two batteries of a cordless CT.

    The CT only sends it in its advertisements (after power-on or a disconnect),
    so the last value is kept, also across restarts.
    """

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "battery"

    def __init__(self, coordinator: FestoolCTCoordinator, index: int) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, f"battery_{index + 1}")
        self._index = index
        self._attr_translation_placeholders = {"index": str(index + 1)}
        self._attr_native_value = coordinator.data.battery_levels[index]

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last level."""
        await super().async_added_to_hass()
        if self._attr_native_value is None and (
            last := await self.async_get_last_sensor_data()
        ):
            value = last.native_value
            if isinstance(value, (int, float, Decimal)):
                self._attr_native_value = int(value)

    @property
    @override
    def available(self) -> bool:
        """The level stays valid while the link is down."""
        return self._attr_native_value is not None

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        level = self.coordinator.data.battery_levels[self._index]
        if level is not None:
            self._attr_native_value = level
        super()._handle_coordinator_update()
