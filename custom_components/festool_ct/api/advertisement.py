"""Parse CT advertisements (docs/PROTOCOL.md, section B.1)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .const import (
    CT_MANUFACTURER_PREFIX,
    FAMILY_CT,
    FESTOOL_COMPANY_ID,
    SERVICE_FMP_UUID,
)

CT_NAME_PREFIX = "CT"
CORDLESS_NAME_PREFIX = "CTLC"

# Manufacturer data of a CT: ``06 01 02 00 00 21 00 00 XX YY``.
# Byte 5 matches the suction setting, bytes 8/9 are believed to be the state of
# charge of the two 18 V batteries of cordless models (not verified).
_MFR_SUCTION = 5
_MFR_BATTERY_1 = 8
_MFR_BATTERY_2 = 9


@dataclass(frozen=True, slots=True)
class CTAdvertisement:
    """Data of a CT advertisement."""

    model: str | None
    serial: str | None
    battery_levels: tuple[int | None, int | None]
    suction: int | None


def _level(data: bytes, index: int) -> int | None:
    if len(data) <= index:
        return None
    value = data[index]
    return value if value <= 100 else None


def split_name(name: str | None) -> tuple[str | None, str | None]:
    """Split ``CTLC SYS I 12345678`` into model and serial number."""
    if not name or not name.startswith(CT_NAME_PREFIX):
        return None, None
    model, _, serial = name.rpartition(" ")
    if model and serial.isdigit():
        return model, serial
    return name, None


def is_cordless(name: str | None) -> bool:
    """Return True if the model runs on batteries."""
    return bool(name and name.startswith(CORDLESS_NAME_PREFIX))


def is_ct_advertisement(
    name: str | None,
    manufacturer_data: Mapping[int, bytes],
    service_data: Mapping[str, bytes],
) -> bool:
    """Return True if the advertisement comes from a CT dust extractor."""
    fmp = service_data.get(SERVICE_FMP_UUID)
    if fmp:
        return fmp[0] == FAMILY_CT
    mfr = manufacturer_data.get(FESTOOL_COMPANY_ID)
    if mfr:
        return mfr[0] == CT_MANUFACTURER_PREFIX
    return bool(name and name.startswith(CT_NAME_PREFIX))


def parse_ct_advertisement(
    name: str | None,
    manufacturer_data: Mapping[int, bytes],
    service_data: Mapping[str, bytes],
) -> CTAdvertisement | None:
    """Parse a CT advertisement, return None if it is not one."""
    if not is_ct_advertisement(name, manufacturer_data, service_data):
        return None
    model, serial = split_name(name)
    mfr = manufacturer_data.get(FESTOOL_COMPANY_ID, b"")
    levels: tuple[int | None, int | None] = (None, None)
    suction: int | None = None
    if mfr and mfr[0] == CT_MANUFACTURER_PREFIX:
        levels = (_level(mfr, _MFR_BATTERY_1), _level(mfr, _MFR_BATTERY_2))
        suction = _level(mfr, _MFR_SUCTION)
    return CTAdvertisement(
        model=model, serial=serial, battery_levels=levels, suction=suction
    )
