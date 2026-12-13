"""Tests for setup, the connection handling and the coordinator."""

from datetime import timedelta
import time
from unittest.mock import patch

from bleak.exc import BleakError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.festool_ct.const import CONF_BATTERY_REFRESH, DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from . import setup_integration
from .conftest import ADDRESS, CT_NAME, CT_SERVICE_INFO, inject, service_info
from .fake_ct import FakeCT

SWITCH = "switch.ctlc_sys_i_12345678"


async def test_setup_connects(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Setup connects right away when the CT advertises."""
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert fake_ct.connected
    assert hass.states.get(SWITCH).state == STATE_OFF

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, ADDRESS.lower()), mock_config_entry.entry_id
    )
    assert device is not None
    assert device.manufacturer == "Festool"
    assert device.model == "CTLC SYS I"
    assert device.serial_number == "12345678"
    assert device.name == CT_NAME

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    assert not fake_ct.connected


async def test_setup_while_switched_off(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A switched off CT does not block setup; it connects once it advertises."""
    await setup_integration(hass, mock_config_entry, advertise=False)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE
    assert not fake_ct.connect_calls

    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert fake_ct.connected
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_reconnect_after_link_loss(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The CT advertises after a disconnect and gets reconnected."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.connect_error = BleakError("out of range")
    fake_ct.drop_link()
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    fake_ct.connect_error = None
    inject(hass, CT_SERVICE_INFO)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert fake_ct.connected
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_poll_and_events(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The state is polled and pushed."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.send_event(1)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_ON

    requests = len(fake_ct.requests)
    fake_ct.power = 3  # changed on the CT without an event
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert len(fake_ct.requests) == requests + 1
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_poll_failure(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A failing poll drops the link and marks the entities unavailable."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.write_error = BleakError("gone")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert not fake_ct.connected
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    fake_ct.write_error = None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_no_connect_without_fresh_advertisement(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """A CT that is off is not an error and is not connected to."""
    await setup_integration(hass, mock_config_entry, advertise=False)
    coordinator = mock_config_entry.runtime_data
    await coordinator.async_refresh()
    assert not fake_ct.connect_calls
    assert coordinator.last_update_success
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    # an old advertisement is not enough
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    fake_ct.drop_link()
    with patch(
        "custom_components.festool_ct.coordinator.monotonic_time_coarse",
        return_value=time.monotonic() + 60,
    ):
        await coordinator.async_refresh()
    assert len(fake_ct.connect_calls) == 1


async def test_every_advertisement_reconnects(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Unchanged advertisements still trigger a connect at once (no debounce)."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.connect_error = BleakError("busy")
    fake_ct.drop_link()
    for attempt in range(1, 4):
        inject(hass, CT_SERVICE_INFO)
        await hass.async_block_till_done()
        assert len(fake_ct.connect_calls) == 1 + attempt
    # adverts relayed by a non-connectable scanner do not count
    inject(hass, service_info(connectable=False))
    await hass.async_block_till_done()
    assert len(fake_ct.connect_calls) == 4

    fake_ct.connect_error = None
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF

    # while connected adverts do nothing
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    assert len(fake_ct.connect_calls) == 5


async def test_migrate_entry(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """1.1 entries get the advertised name from the title."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=CT_NAME,
        unique_id=ADDRESS.lower(),
        data={"address": ADDRESS},
        minor_version=1,
    )
    await setup_integration(hass, entry)
    assert entry.minor_version == 2
    assert entry.data == {"address": ADDRESS, "name": CT_NAME}

    future = MockConfigEntry(domain=DOMAIN, version=2, data={"address": "x"})
    future.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(future.entry_id)
    assert future.state is ConfigEntryState.MIGRATION_ERROR


async def test_renamed_entry_keeps_battery(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Renaming the entry does not change model, serial or battery sensors."""
    await setup_integration(hass, mock_config_entry)
    hass.config_entries.async_update_entry(mock_config_entry, title="Werkstatt")
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.runtime_data.cordless
    assert hass.states.get("sensor.ctlc_sys_i_12345678_battery_1").state == "85"


async def test_auth_error_starts_reauth(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """A refused bond starts the reauth flow and pauses reconnecting."""
    fake_ct.connect_error = BleakError("Authentication Failed")
    await setup_integration(hass, mock_config_entry)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    calls = len(fake_ct.connect_calls)
    await mock_config_entry.runtime_data.async_refresh()
    assert len(fake_ct.connect_calls) == calls


async def test_battery_refresh(
    hass: HomeAssistant,
    fake_ct: FakeCT,
) -> None:
    """With the option set the link is dropped while idle to get fresh levels."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=CT_NAME,
        unique_id=ADDRESS.lower(),
        data={"address": ADDRESS, "name": CT_NAME},
        minor_version=2,
        options={CONF_BATTERY_REFRESH: 10},
    )
    await setup_integration(hass, entry)
    fake_ct.send_event(1)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10))
    await hass.async_block_till_done()
    assert fake_ct.connected  # motor runs, keep the link

    fake_ct.send_event(3)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10))
    await hass.async_block_till_done()
    assert not fake_ct.connected
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    # the CT advertises its levels and gets reconnected
    inject(hass, CT_SERVICE_INFO)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert fake_ct.connected

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_backoff_after_repeated_failures(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Five failed attempts in a row pause connecting for a while."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.connect_error = BleakError("busy")
    fake_ct.drop_link()
    for _ in range(5):
        inject(hass, CT_SERVICE_INFO)
        await hass.async_block_till_done()
    assert len(fake_ct.connect_calls) == 6
    fake_ct.connect_error = None
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    assert len(fake_ct.connect_calls) == 6
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE

    # the pause is over
    mock_config_entry.runtime_data._backoff_until = 0
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_reconnect_through_proxy_with_bond(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """A bonded CT behind an ESPHome proxy reconnects without a reauth."""
    fake_ct.paired = True
    fake_ct.app_mode = False
    fake_ct.encryption_required = True
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(SWITCH).state == STATE_OFF

    # Switched off and on again: the CT advertises and HA reconnects.
    fake_ct.drop_link()
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE
    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert not any(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
