"""Coordinator for the Festool CT integration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
from typing import override

from bluetooth_data_tools import monotonic_time_coarse

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    CTState,
    FestoolAuthenticationError,
    FestoolCT,
    FestoolError,
    parse_ct_advertisement,
)
from .api.advertisement import is_cordless
from .const import (
    ADVERTISEMENT_MAX_AGE,
    CONF_BATTERY_REFRESH,
    CONNECT_BACKOFF_SECONDS,
    CONNECT_FAILURES_BEFORE_BACKOFF,
    DEFAULT_BATTERY_REFRESH,
    DOMAIN,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type FestoolCTConfigEntry = ConfigEntry[FestoolCTCoordinator]


@dataclass(frozen=True, slots=True)
class FestoolCTData:
    """Data of a CT."""

    connected: bool = False
    state: CTState = field(default_factory=CTState)
    battery_levels: tuple[int | None, int | None] = (None, None)


class FestoolCTCoordinator(DataUpdateCoordinator[FestoolCTData]):
    """Keep a permanent connection to a CT.

    A CT in standby is silent unless something is connected, so the link must
    stay up. It only advertises for ~15 s after power-on and for ~4 s after a
    central disconnects, so every advertisement starts a connection attempt at
    once (not debounced). A CT that is switched off is not an error: the control
    entities just become unavailable until it advertises again.
    """

    config_entry: FestoolCTConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: FestoolCTConfigEntry, device: FestoolCT
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=device.name,
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self.device = device
        self.cordless = is_cordless(entry.data.get(CONF_NAME))
        self.data = FestoolCTData()
        self._lock = asyncio.Lock()
        self._connect_task: asyncio.Task[None] | None = None
        self._last_advertisement: float | None = None
        self._connect_failures = 0
        self._backoff_until = 0.0
        self._unsub_battery_refresh: CALLBACK_TYPE | None = None

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Start listening; returns a function that stops everything."""
        unsubs = [
            # Fires for every advertisement, also unchanged ones: the CT sends
            # the same payload after every disconnect.
            bluetooth.async_register_advertisement_callback(
                self.hass, self._async_handle_advertisement, self.device.address
            ),
            self.device.register_state_callback(self._async_handle_state),
            self.device.register_disconnect_callback(self._async_handle_disconnect),
        ]
        if service_info := bluetooth.async_last_service_info(
            self.hass, self.device.address, connectable=True
        ):
            self._async_handle_advertisement(service_info)
        self._async_start_battery_refresh()

        @callback
        def _async_stop() -> None:
            for unsub in unsubs:
                unsub()
            if self._unsub_battery_refresh:
                self._unsub_battery_refresh()

        return _async_stop

    @callback
    def _async_start_battery_refresh(self) -> None:
        """Start the optional battery refresh timer (options reload the entry)."""
        minutes: int = self.config_entry.options.get(
            CONF_BATTERY_REFRESH, DEFAULT_BATTERY_REFRESH
        )
        if minutes and self.cordless:
            self._unsub_battery_refresh = async_track_time_interval(
                self.hass,
                self._async_battery_refresh,
                timedelta(minutes=minutes),
                name=f"{DOMAIN} battery refresh",
            )

    async def _async_battery_refresh(self, _now: datetime) -> None:
        """Drop the link while the CT is idle so it advertises its battery levels.

        The CT advertises for ~4 s after a central disconnects; the first
        advertisement updates the levels and reconnects.
        """
        async with self._lock:
            if not self.device.is_connected or self.data.state.is_on is not False:
                return
            _LOGGER.debug("%s: reconnecting to refresh the battery levels", self.name)
            await self.device.disconnect()
            self._last_advertisement = None
            self._async_publish(replace(self.data, connected=False))

    @override
    async def async_shutdown(self) -> None:
        """Disconnect when the entry is unloaded."""
        await super().async_shutdown()
        await self.device.disconnect()

    @callback
    def _async_publish(self, data: FestoolCTData) -> None:
        """Push new data without touching the polling state."""
        if data.connected != self.data.connected:
            if data.connected:
                _LOGGER.info("%s is connected", self.name)
            else:
                _LOGGER.info("%s is unavailable (connection closed)", self.name)
        if data == self.data:
            return
        self.data = data
        self.async_update_listeners()

    @callback
    def _async_schedule_connect(self) -> None:
        """Connect now unless connected or already connecting."""
        if self.device.is_connected or (
            self._connect_task is not None and not self._connect_task.done()
        ):
            return
        self._connect_task = self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{DOMAIN} connect {self.name}"
        )

    def _advertised_recently(self) -> bool:
        return (
            self._last_advertisement is not None
            and monotonic_time_coarse() - self._last_advertisement
            < ADVERTISEMENT_MAX_AGE
        )

    @callback
    def _async_handle_advertisement(
        self, service_info: BluetoothServiceInfoBleak
    ) -> None:
        if not service_info.connectable:
            return
        self._last_advertisement = service_info.time
        self.device.set_ble_device(service_info.device)
        advertisement = parse_ct_advertisement(
            service_info.name, service_info.manufacturer_data, service_info.service_data
        )
        if advertisement is not None and self.cordless:
            new = advertisement.battery_levels
            old = self.data.battery_levels
            self._async_publish(
                replace(
                    self.data,
                    battery_levels=(
                        new[0] if new[0] is not None else old[0],
                        new[1] if new[1] is not None else old[1],
                    ),
                )
            )
        self._async_schedule_connect()

    @callback
    def _async_handle_state(self, state: CTState) -> None:
        self._async_publish(replace(self.data, connected=True, state=state))

    @callback
    def _async_handle_disconnect(self) -> None:
        # The CT advertises a few seconds later, which reconnects.
        self._last_advertisement = None
        self._async_publish(replace(self.data, connected=False))

    @override
    async def _async_update_data(self) -> FestoolCTData:
        """Query the state, or connect if the CT advertised recently."""
        async with self._lock:
            if self.device.is_connected:
                await self._async_query_state()
            elif (
                not self._advertised_recently()
                or monotonic_time_coarse() < self._backoff_until
            ):
                # Switched off, out of range or backing off: not an error.
                return replace(self.data, connected=False)
            else:
                await self._async_connect()
            return replace(self.data, connected=True, state=self.device.state)

    async def _async_query_state(self) -> None:
        try:
            await self.device.query_state()
        except FestoolError as err:
            await self.device.disconnect()
            self._async_publish(replace(self.data, connected=False))
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"name": self.name, "error": str(err)},
            ) from err

    async def _async_connect(self) -> None:
        if any(self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
            # The reauth flow needs the CT for itself.
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="authentication_failed",
                translation_placeholders={"name": self.name},
            )
        # The advertisement callback fires for every scanner that hears the CT,
        # weak ones included; connect through the best connectable path.
        if ble_device := bluetooth.async_ble_device_from_address(
            self.hass, self.device.address, connectable=True
        ):
            self.device.set_ble_device(ble_device)
        try:
            await self.device.connect()
        except FestoolAuthenticationError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="authentication_failed",
                translation_placeholders={"name": self.name},
            ) from err
        except FestoolError as err:
            self._connect_failures += 1
            if self._connect_failures >= CONNECT_FAILURES_BEFORE_BACKOFF:
                # The CT advertises again after every failed attempt; do not
                # hold a connection slot in a loop.
                _LOGGER.warning(
                    "%s: %s failed connection attempts, pausing for %s s",
                    self.name,
                    self._connect_failures,
                    CONNECT_BACKOFF_SECONDS,
                )
                self._connect_failures = 0
                self._backoff_until = monotonic_time_coarse() + CONNECT_BACKOFF_SECONDS
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"name": self.name, "error": str(err)},
            ) from err
        self._connect_failures = 0
