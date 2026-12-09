"""Base entity for the Festool CT integration."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import override

from homeassistant.const import CONF_NAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import FestoolError
from .api.advertisement import split_name
from .const import DOMAIN, MANUFACTURER
from .coordinator import FestoolCTCoordinator


class FestoolCTEntity(CoordinatorEntity[FestoolCTCoordinator]):
    """Base class for Festool CT entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FestoolCTCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        address = coordinator.device.address
        entry = coordinator.config_entry
        model, serial = split_name(entry.data.get(CONF_NAME))
        self._attr_unique_id = f"{format_mac(address)}_{key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, address)},
            identifiers={(DOMAIN, format_mac(address))},
            manufacturer=MANUFACTURER,
            model=model,
            serial_number=serial,
            name=entry.title,
        )

    @property
    @override
    def available(self) -> bool:
        """Control entities need a live link."""
        return super().available and self.coordinator.data.connected

    async def _async_command(self, command: Awaitable[object]) -> None:
        """Run a device command and turn errors into Home Assistant errors."""
        try:
            await command
        except FestoolError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={
                    "name": self.coordinator.name,
                    "error": str(err),
                },
            ) from err
