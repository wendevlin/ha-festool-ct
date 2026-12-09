"""Tests for the switch, number, button and sensor entities."""

from bleak.exc import BleakError
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)

from custom_components.festool_ct.api.const import FESTOOL_COMPANY_ID
from custom_components.festool_ct.api.protocol import FIELD_CT_CONTROL, FIELD_IDENTIFY
from custom_components.festool_ct.const import DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.components.number import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import setup_integration
from .conftest import CORDED_SERVICE_INFO, CT_NAME, inject, service_info
from .fake_ct import FakeCT

SWITCH = "switch.ctlc_sys_i_12345678"
SUCTION = "number.ctlc_sys_i_12345678_suction_power"
IDENTIFY = "button.ctlc_sys_i_12345678_identify"
BATTERY_1 = "sensor.ctlc_sys_i_12345678_battery_1"
BATTERY_2 = "sensor.ctlc_sys_i_12345678_battery_2"


async def test_entities(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """All entities are created with stable unique ids."""
    await setup_integration(hass, mock_config_entry)
    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )
    assert {entry.unique_id: entry.entity_id for entry in entries} == {
        "c1:23:45:67:89:ab_power": SWITCH,
        "c1:23:45:67:89:ab_suction": SUCTION,
        "c1:23:45:67:89:ab_identify": IDENTIFY,
        "c1:23:45:67:89:ab_battery_1": BATTERY_1,
        "c1:23:45:67:89:ab_battery_2": BATTERY_2,
    }
    assert hass.states.get(SUCTION).state == "33"
    assert hass.states.get(BATTERY_1).state == "85"
    assert hass.states.get(BATTERY_2).state == "87"
    assert hass.states.get(BATTERY_1).attributes["unit_of_measurement"] == "%"


async def test_switch(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The switch starts and stops the motor."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        "switch", SERVICE_TURN_ON, {ATTR_ENTITY_ID: SWITCH}, blocking=True
    )
    assert fake_ct.power == 1
    assert hass.states.get(SWITCH).state == STATE_ON
    await hass.services.async_call(
        "switch", SERVICE_TURN_OFF, {ATTR_ENTITY_ID: SWITCH}, blocking=True
    )
    assert fake_ct.power == 3
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_number(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The number sets the suction power."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        "number",
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: SUCTION, ATTR_VALUE: 70},
        blocking=True,
    )
    assert fake_ct.suction == 70
    assert hass.states.get(SUCTION).state == "70"


async def test_identify(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The button identifies the CT."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        "button", SERVICE_PRESS, {ATTR_ENTITY_ID: IDENTIFY}, blocking=True
    )
    assert FIELD_IDENTIFY in fake_ct.requests[-1][1]


@pytest.mark.parametrize(
    ("domain", "service", "entity_id", "data"),
    [
        ("switch", SERVICE_TURN_ON, SWITCH, {}),
        ("number", SERVICE_SET_VALUE, SUCTION, {ATTR_VALUE: 50}),
        ("button", SERVICE_PRESS, IDENTIFY, {}),
    ],
)
async def test_command_error(
    hass: HomeAssistant,
    fake_ct: FakeCT,
    mock_config_entry: MockConfigEntry,
    domain: str,
    service: str,
    entity_id: str,
    data: dict[str, int],
) -> None:
    """Failed commands raise a translated error."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.write_error = BleakError("gone")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
        )
    assert err.value.translation_key == "command_failed"
    assert err.value.translation_placeholders == {"name": CT_NAME, "error": "gone"}
    assert (
        not any(FIELD_CT_CONTROL in fields for _, fields in fake_ct.requests[1:])
        or domain != "button"
    )


async def test_battery_levels_kept(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Battery levels survive a lost link and update from advertisements."""
    await setup_integration(hass, mock_config_entry)
    fake_ct.connect_error = BleakError("off")
    fake_ct.drop_link()
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE
    assert hass.states.get(BATTERY_1).state == "85"

    # an advertisement without levels keeps the old ones
    inject(
        hass,
        service_info(
            manufacturer_data={
                FESTOOL_COMPANY_ID: bytes.fromhex("0601020000210000ff50")
            }
        ),
    )
    await hass.async_block_till_done()
    assert hass.states.get(BATTERY_1).state == "85"
    assert hass.states.get(BATTERY_2).state == "80"


async def test_battery_restore(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The last levels are restored after a restart while the CT is off."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(BATTERY_1, "42"),
                {"native_value": 42, "native_unit_of_measurement": "%"},
            )
        ],
    )
    await setup_integration(hass, mock_config_entry, advertise=False)
    assert hass.states.get(BATTERY_1).state == "42"
    assert hass.states.get(BATTERY_2).state == STATE_UNAVAILABLE


async def test_corded_has_no_battery(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """Corded CTs get no battery sensors."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=CORDED_SERVICE_INFO.name,
        unique_id=CORDED_SERVICE_INFO.address.lower(),
        data={"address": CORDED_SERVICE_INFO.address},
    )
    entry.add_to_hass(hass)
    inject(hass, CORDED_SERVICE_INFO)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("switch.ctl_midi_i_12345678").state == STATE_OFF
    assert not hass.states.async_entity_ids("sensor")
