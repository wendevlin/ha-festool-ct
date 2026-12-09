"""Config flow for the Festool CT integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any, override

import probatio

from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
    async_discovered_service_info,
    async_process_advertisements,
)
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from .api import (
    FestoolAuthenticationError,
    FestoolCT,
    FestoolError,
    is_ct_advertisement,
)
from .const import CONF_BATTERY_REFRESH, DEFAULT_BATTERY_REFRESH, DOMAIN, SCAN_TIMEOUT
from .coordinator import FestoolCTConfigEntry

_LOGGER = logging.getLogger(__name__)


def _is_ct(service_info: BluetoothServiceInfoBleak) -> bool:
    return service_info.connectable and is_ct_advertisement(
        service_info.name, service_info.manufacturer_data, service_info.service_data
    )


def _title(service_info: BluetoothServiceInfoBleak) -> str:
    return service_info.name or service_info.address


class FestoolCTConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for a Festool CT.

    The CT must be in app mode (hold the Bluetooth button for 3 s until it
    blinks fast) to bond; afterwards it reconnects on its own.
    """

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._scan_task: asyncio.Task[BluetoothServiceInfoBleak] | None = None
        self._reauth_address: str | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: FestoolCTConfigEntry,
    ) -> FestoolCTOptionsFlow:
        """Return the options flow."""
        return FestoolCTOptionsFlow()

    @override
    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a Bluetooth discovery."""
        if not _is_ct(discovery_info):
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()
        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_pair()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick a discovered CT."""
        if user_input is not None:
            self._discovery_info = self._discovered[user_input[CONF_ADDRESS]]
            return await self._async_step_found()

        for service_info in async_discovered_service_info(self.hass):
            if self._is_new_ct(service_info):
                self._discovered[service_info.address] = service_info
        if not self._discovered:
            # A CT only advertises briefly after power-on or in app mode, so
            # wait for it instead of giving up at once.
            return await self.async_step_scan()

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_ADDRESS): probatio.In(
                        {
                            address: f"{_title(info)} ({address})"
                            for address, info in self._discovered.items()
                        }
                    )
                }
            ),
        )

    @callback
    def _is_new_ct(self, service_info: BluetoothServiceInfoBleak) -> bool:
        """Return if the advertisement is a CT this flow is looking for."""
        if not _is_ct(service_info):
            return False
        if self._reauth_address is not None:
            return service_info.address == self._reauth_address
        return format_mac(service_info.address) not in self._async_current_ids(
            include_ignore=False
        )

    async def _async_wait_for_ct(self) -> BluetoothServiceInfoBleak:
        return await async_process_advertisements(
            self.hass,
            self._is_new_ct,
            BluetoothCallbackMatcher(connectable=True),
            BluetoothScanningMode.ACTIVE,
            SCAN_TIMEOUT,
        )

    async def async_step_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait until the user puts a CT in app mode."""
        if self._scan_task is None:
            self._scan_task = self.hass.async_create_task(
                self._async_wait_for_ct(), eager_start=False
            )
        if not self._scan_task.done():
            return self.async_show_progress(
                step_id="scan",
                progress_action="scan",
                progress_task=self._scan_task,
                description_placeholders={"timeout": str(SCAN_TIMEOUT)},
            )
        task, self._scan_task = self._scan_task, None
        try:
            self._discovery_info = task.result()
        except TimeoutError:
            return self.async_show_progress_done(next_step_id="scan_timeout")
        return self.async_show_progress_done(next_step_id="scan_found")

    async def async_step_scan_found(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Continue with the CT the scan found."""
        return await self._async_step_found()

    async def async_step_scan_timeout(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to search again."""
        if user_input is not None:
            return await self.async_step_scan()
        return self.async_show_form(
            step_id="scan_timeout",
            description_placeholders={"timeout": str(SCAN_TIMEOUT)},
        )

    async def _async_step_found(self) -> ConfigFlowResult:
        """Set up the CT in self._discovery_info."""
        assert self._discovery_info is not None
        if self.source != SOURCE_REAUTH:
            await self.async_set_unique_id(
                format_mac(self._discovery_info.address), raise_on_progress=False
            )
            self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {
            "name": self._get_reauth_entry().title
            if self.source == SOURCE_REAUTH
            else _title(self._discovery_info)
        }
        return await self.async_step_pair()

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for app mode, then bond with the CT."""
        assert self._discovery_info is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            ble_device = async_ble_device_from_address(
                self.hass, self._discovery_info.address, connectable=True
            )
            if ble_device is None:
                errors["base"] = "cannot_connect"
            elif error := await self._async_try_pair(
                FestoolCT(ble_device.address, _title(self._discovery_info), ble_device)
            ):
                errors["base"] = error
            elif self.source == SOURCE_REAUTH:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), reason="reauth_successful"
                )
            else:
                return self.async_create_entry(
                    title=_title(self._discovery_info),
                    data={
                        CONF_ADDRESS: self._discovery_info.address,
                        CONF_NAME: self._discovery_info.name,
                    },
                )
        return self.async_show_form(
            step_id="pair",
            errors=errors,
            description_placeholders={"name": _title(self._discovery_info)},
        )

    async def _async_try_pair(self, device: FestoolCT) -> str | None:
        """Bond and do a handshake; return an error key or None.

        A refused bond is retried once after removing our old key, which
        BlueZ would otherwise keep using instead of pairing again.
        """
        try:
            try:
                await device.connect(pair=True)
            except FestoolAuthenticationError:
                await device.unpair()
                await device.connect(pair=True)
        except FestoolAuthenticationError:
            return "pairing_failed"
        except NotImplementedError:
            return "pairing_not_supported"
        except FestoolError:
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while pairing with %s", device.name)
            return "unknown"
        finally:
            await device.disconnect()
        return None

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Bond again after the CT forgot us."""
        self._reauth_address = entry_data[CONF_ADDRESS]
        for service_info in async_discovered_service_info(self.hass):
            if self._is_new_ct(service_info):
                self._discovery_info = service_info
                return await self._async_step_found()
        return await self.async_step_scan()


class FestoolCTOptionsFlow(OptionsFlowWithReload):
    """Options of a Festool CT."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_BATTERY_REFRESH: int(user_input[CONF_BATTERY_REFRESH])}
            )
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_BATTERY_REFRESH,
                        default=self.config_entry.options.get(
                            CONF_BATTERY_REFRESH, DEFAULT_BATTERY_REFRESH
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=240,
                            step=5,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
        )
