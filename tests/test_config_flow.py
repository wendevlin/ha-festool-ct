"""Tests for the config flow."""

import asyncio
from unittest.mock import patch

from bleak.exc import BleakError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.festool_ct.const import CONF_BATTERY_REFRESH, DOMAIN
from homeassistant.config_entries import (
    SOURCE_BLUETOOTH,
    SOURCE_USER,
    ConfigFlowResult,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import (
    ADDRESS,
    BATTERY_SERVICE_INFO,
    CORDED_SERVICE_INFO,
    CT_NAME,
    CT_SERVICE_INFO,
    inject,
    service_info,
)
from .fake_ct import FakeCT


async def _start_discovery(hass: HomeAssistant) -> ConfigFlowResult:
    """Let the CT advertise and start the discovery flow.

    The Bluetooth manager may already have started the same flow on its own;
    then that one is continued.
    """
    inject(hass, CT_SERVICE_INFO)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=CT_SERVICE_INFO
    )
    if result["type"] is FlowResultType.ABORT:
        assert result["reason"] == "already_in_progress"
        (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        result = await hass.config_entries.flow.async_configure(flow["flow_id"])
    return result


async def test_bluetooth_discovery(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """A discovered CT is paired and set up."""
    result = await _start_discovery(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    assert result["description_placeholders"] == {"name": CT_NAME}

    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == CT_NAME
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_NAME: CT_NAME}
    assert result["result"].unique_id == ADDRESS.lower()
    assert fake_ct.paired
    assert not fake_ct.connected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakError("Authentication Failed"), "pairing_failed"),
        (BleakError("abort"), "cannot_connect"),
        (NotImplementedError(), "pairing_not_supported"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_pair_errors(
    hass: HomeAssistant, fake_ct: FakeCT, error: Exception, expected: str
) -> None:
    """Pairing errors are shown and the user can retry."""
    result = await _start_discovery(hass)
    fake_ct.connect_error = error
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    fake_ct.connect_error = None
    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_pair_device_gone(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """The CT went out of range before submitting."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=CT_SERVICE_INFO
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_discovery_not_supported(hass: HomeAssistant) -> None:
    """Batteries are not CTs."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=BATTERY_SERVICE_INFO
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A configured CT is not offered again."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=CT_SERVICE_INFO
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_flow(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The user picks one of the discovered CTs; configured ones are hidden."""
    other = service_info(name="CTLC MIDI I 1", address="C1:23:45:67:89:EF")
    mock_config_entry.add_to_hass(hass)
    for info in (CT_SERVICE_INFO, other, BATTERY_SERVICE_INFO, CORDED_SERVICE_INFO):
        inject(hass, info)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    options = result["data_schema"].schema[CONF_ADDRESS].container  # type: ignore[union-attr]
    assert set(options) == {other.address, CORDED_SERVICE_INFO.address}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: CORDED_SERVICE_INFO.address}
    )
    assert result["step_id"] == "pair"
    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "CTL MIDI I 12345678"


async def test_user_flow_waits_for_ct(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """Without a CT in range the flow waits until one advertises."""
    inject(hass, BATTERY_SERVICE_INFO)
    inject(hass, service_info(address="C1:23:45:67:89:00", connectable=False))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "scan"
    assert result["progress_action"] == "scan"

    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"

    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_NAME: CT_NAME}


async def test_user_flow_scan_timeout(hass: HomeAssistant) -> None:
    """After a fruitless search the user can search again."""
    with patch("custom_components.festool_ct.config_flow.SCAN_TIMEOUT", 0):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "scan_timeout"

    inject(hass, CT_SERVICE_INFO)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "pair"


async def test_user_flow_scan_ignores_configured_ct(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A CT that is already set up does not end the search."""
    mock_config_entry.add_to_hass(hass)
    inject(hass, CT_SERVICE_INFO)
    with patch("custom_components.festool_ct.config_flow.SCAN_TIMEOUT", 0):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "scan_timeout"


async def test_user_flow_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A CT configured while the user flow was open aborts."""
    inject(hass, CT_SERVICE_INFO)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: ADDRESS}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Reauth pairs again."""
    mock_config_entry.add_to_hass(hass)
    inject(hass, CORDED_SERVICE_INFO)
    inject(hass, CT_SERVICE_INFO)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "pair"
    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert fake_ct.paired


async def test_reauth_waits_for_ct(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """Reauth waits until the CT advertises; other CTs are ignored."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.SHOW_PROGRESS

    # Do not block until done here: that would wait for the search to time out.
    inject(hass, CORDED_SERVICE_INFO)
    await asyncio.sleep(0)
    assert hass.config_entries.flow.async_get(result["flow_id"])["step_id"] == "scan"

    inject(hass, CT_SERVICE_INFO)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "pair"
    assert result["description_placeholders"] == {"name": mock_config_entry.title}
    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["reason"] == "reauth_successful"


async def test_options(
    hass: HomeAssistant, fake_ct: FakeCT, mock_config_entry: MockConfigEntry
) -> None:
    """The battery refresh interval can be set."""
    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.festool_ct.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )
        assert result["step_id"] == "init"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_BATTERY_REFRESH: 15.0}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {CONF_BATTERY_REFRESH: 15}


async def test_pair_removes_stale_bond(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """A refused bond is removed and pairing retried once."""
    result = await _start_discovery(hass)
    calls = 0
    real_connect = fake_ct.establish_connection

    async def refuse_once(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise BleakError("Authentication Failed")
        return await real_connect(*args, **kwargs)  # type: ignore[arg-type]

    with (
        patch(
            "custom_components.festool_ct.api.client.establish_connection", refuse_once
        ),
        patch("custom_components.festool_ct.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert fake_ct.unpair_calls == 1
    assert fake_ct.paired


async def test_pair_unpair_impossible(hass: HomeAssistant, fake_ct: FakeCT) -> None:
    """If the CT cannot even be reached to unpair, pairing fails."""
    result = await _start_discovery(hass)
    fake_ct.connect_error = BleakError("Authentication Failed")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "pairing_failed"}
    assert fake_ct.unpair_calls == 0
