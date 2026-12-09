"""Tests for the advertisement parser."""

import pytest

from custom_components.festool_ct.api import (
    CTAdvertisement,
    is_ct_advertisement,
    parse_ct_advertisement,
)
from custom_components.festool_ct.api.advertisement import is_cordless, split_name
from custom_components.festool_ct.api.const import FESTOOL_COMPANY_ID, SERVICE_FMP_UUID

CT_SERVICE_DATA = {
    SERVICE_FMP_UUID: bytes.fromhex("077efc9e00b8f1650205000201 0e65".replace(" ", ""))
}
CT_MFR = {FESTOOL_COMPANY_ID: bytes.fromhex("06010200002100005557")}
BATTERY_SERVICE_DATA = {
    SERVICE_FMP_UUID: bytes.fromhex(
        "01621100 0007fad2ef1355f9dd866a5705".replace(" ", "")
    )
}
BATTERY_MFR = {FESTOOL_COMPANY_ID: bytes.fromhex("00aa4ba100214bbc00")}


def test_parse_cordless_ct() -> None:
    """Battery levels and suction come from the manufacturer data."""
    assert parse_ct_advertisement(
        "CTLC SYS I 12345678", CT_MFR, CT_SERVICE_DATA
    ) == CTAdvertisement(
        model="CTLC SYS I",
        serial="12345678",
        battery_levels=(0x55, 0x57),
        suction=0x21,
    )


def test_parse_without_manufacturer_data() -> None:
    """Service data alone identifies a CT."""
    advertisement = parse_ct_advertisement(None, {}, CT_SERVICE_DATA)
    assert advertisement == CTAdvertisement(None, None, (None, None), None)


def test_battery_is_not_a_ct() -> None:
    """Batteries use the same UUIDs with another family byte."""
    assert (
        parse_ct_advertisement(
            "BP18 5,2 ASI 12340002", BATTERY_MFR, BATTERY_SERVICE_DATA
        )
        is None
    )
    assert not is_ct_advertisement(None, BATTERY_MFR, {})
    assert is_ct_advertisement(None, CT_MFR, {})
    assert is_ct_advertisement("CTL MIDI", {}, {})
    assert not is_ct_advertisement(None, {}, {})


def test_out_of_range_levels() -> None:
    """Values above 100 % and short data are ignored."""
    advertisement = parse_ct_advertisement(
        "CTLC MINI I", {FESTOOL_COMPANY_ID: bytes.fromhex("0601020000ff0000ff")}, {}
    )
    assert advertisement is not None
    assert advertisement.battery_levels == (None, None)
    assert advertisement.suction is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("CTLC SYS I 12345678", ("CTLC SYS I", "12345678")),
        ("CTLC SYS I", ("CTLC SYS I", None)),
        ("CTM", ("CTM", None)),
        ("BP18", (None, None)),
        (None, (None, None)),
    ],
)
def test_split_name(name: str | None, expected: tuple[str | None, str | None]) -> None:
    """Model and serial number are split from the name."""
    assert split_name(name) == expected


def test_is_cordless() -> None:
    """Only CTLC models run on batteries."""
    assert is_cordless("CTLC MIDI I 1")
    assert not is_cordless("CTL MIDI")
    assert not is_cordless(None)
