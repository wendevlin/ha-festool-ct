"""Fixtures for the Festool CT tests."""

from __future__ import annotations

from collections.abc import Generator
import time
from unittest.mock import patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from habluetooth import BluetoothServiceInfoBleak, get_manager
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.festool_ct.api.const import FESTOOL_COMPANY_ID, SERVICE_FMP_UUID
from custom_components.festool_ct.const import DOMAIN
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant

from .fake_ct import FakeCT

ADDRESS = "C1:23:45:67:89:AB"
CT_NAME = "CTLC SYS I 12345678"
CT_SERVICE_DATA = {SERVICE_FMP_UUID: bytes.fromhex("077efc9e00b8f165020500020e65")}
CT_MFR = {FESTOOL_COMPANY_ID: bytes.fromhex("06010200002100005557")}


def service_info(
    name: str | None = CT_NAME,
    address: str = ADDRESS,
    manufacturer_data: dict[int, bytes] | None = None,
    service_data: dict[str, bytes] | None = None,
    connectable: bool = True,
) -> BluetoothServiceInfoBleak:
    """Return a service info of a CT advertisement."""
    manufacturer_data = CT_MFR if manufacturer_data is None else manufacturer_data
    service_data = CT_SERVICE_DATA if service_data is None else service_data
    return BluetoothServiceInfoBleak(
        name=name or "",
        address=address,
        rssi=-60,
        manufacturer_data=manufacturer_data,
        service_data=service_data,
        service_uuids=[],
        source="local",
        device=BLEDevice(address, name, None),
        advertisement=AdvertisementData(
            local_name=name,
            manufacturer_data=manufacturer_data,
            service_data=service_data,
            service_uuids=[],
            rssi=-60,
            tx_power=-127,
            platform_data=(),
        ),
        connectable=connectable,
        time=time.monotonic(),
        tx_power=-127,
    )


CT_SERVICE_INFO = service_info()
CORDED_SERVICE_INFO = service_info(
    name="CTL MIDI I 12345678",
    address="C1:23:45:67:89:CD",
    manufacturer_data={FESTOOL_COMPANY_ID: bytes.fromhex("06010200002100000000")},
)
BATTERY_SERVICE_INFO = service_info(
    name="BP18 5,2 ASI 12340002",
    address="E7:00:00:00:00:02",
    manufacturer_data={FESTOOL_COMPANY_ID: bytes.fromhex("0022109900224bbc00")},
    service_data={
        SERVICE_FMP_UUID: bytes.fromhex("016211000007fad2ef1355f9dd866a5705")
    },
)


def inject(hass: HomeAssistant, info: BluetoothServiceInfoBleak) -> None:
    """Inject an advertisement into the Bluetooth manager."""
    info.time = time.monotonic()
    get_manager().scanner_adv_received(info)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable the custom integration."""


@pytest.fixture(autouse=True)
def mock_bluetooth(enable_bluetooth: None) -> None:
    """Start Bluetooth for every test."""


@pytest.fixture
def fake_ct() -> Generator[FakeCT]:
    """Replace the Bluetooth connection with a fake CT."""
    fake = FakeCT()
    with (
        patch(
            "custom_components.festool_ct.api.client.establish_connection",
            fake.establish_connection,
        ),
    ):
        yield fake


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return the config entry of a cordless CT."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=CT_NAME,
        unique_id=ADDRESS.lower(),
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: CT_NAME},
        minor_version=2,
    )
