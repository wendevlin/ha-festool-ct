"""Constants of the Festool Bluetooth protocols (see docs/PROTOCOL.md)."""

from typing import Final

FESTOOL_COMPANY_ID: Final = 0x044F

SERVICE_FMP_UUID: Final = "0000fe39-0000-1000-8000-00805f9b34fb"
SERVICE_ASI_UUID: Final = "0000fe3a-0000-1000-8000-00805f9b34fb"

FMP_WRITE_UUID: Final = "3734fe01-c847-11e6-9d9d-cec0c932ce01"
FMP_NOTIFY_UUID: Final = "3734fe02-c847-11e6-9d9d-cec0c932ce01"
FMP_WRITE_NO_RESPONSE_UUID: Final = "3734fe03-c847-11e6-9d9d-cec0c932ce01"

# FE39 service data "family" byte.
FAMILY_BATTERY: Final = 0x01
FAMILY_CT: Final = 0x07

# First byte of the 0x044F manufacturer data of a CT.
CT_MANUFACTURER_PREFIX: Final = 0x06

ROUTE_APP_TO_MAIN: Final = 0x41
ROUTE_APP_TO_BLE: Final = 0x21

FRAME_START: Final = 0x02
MAX_CHUNK: Final = 20

SUCTION_MIN: Final = 20
SUCTION_MAX: Final = 100
