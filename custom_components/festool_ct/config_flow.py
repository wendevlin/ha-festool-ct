"""Config flow for the Festool CT integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any, override

import probatio

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
    async_discovered_service_info,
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
from .const import CONF_BATTERY_REFRESH, DEFAULT_BATTERY_REFRESH, DOMAIN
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
            discovery_info = self._discovered[user_input[CONF_ADDRESS]]
            await self.async_set_unique_id(
                format_mac(discovery_info.address), raise_on_progress=False
            )
            self._abort_if_unique_id_configured()
            self._discovery_info = discovery_info
            self.context["title_placeholders"] = {"name": _title(discovery_info)}
            return await self.async_step_pair()

        current = self._async_current_ids(include_ignore=False)
        for service_info in async_discovered_service_info(self.hass):
            if format_mac(service_info.address) in current or not _is_ct(service_info):
                continue
            self._discovered[service_info.address] = service_info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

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
        entry = self._get_reauth_entry()
        address: str = entry_data[CONF_ADDRESS]
        self._discovery_info = None
        for service_info in async_discovered_service_info(self.hass):
            if service_info.address == address:
                self._discovery_info = service_info
                break
        if self._discovery_info is None:
            return self.async_abort(reason="no_devices_found")
        self.context["title_placeholders"] = {"name": entry.title}
        return await self.async_step_pair()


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
