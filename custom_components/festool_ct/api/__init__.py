"""Standalone Festool CT Bluetooth library.

This package has no Home Assistant imports so it can be extracted into its own
PyPI package (``festool-ble``) without changes.
"""

from .advertisement import CTAdvertisement, is_ct_advertisement, parse_ct_advertisement
from .client import FestoolCT
from .exceptions import (
    FestoolAuthenticationError,
    FestoolConnectionError,
    FestoolError,
    FestoolProtocolError,
    FestoolTimeoutError,
)
from .protocol import CTState, PowerState

__all__ = [
    "CTAdvertisement",
    "CTState",
    "FestoolAuthenticationError",
    "FestoolCT",
    "FestoolConnectionError",
    "FestoolError",
    "FestoolProtocolError",
    "FestoolTimeoutError",
    "PowerState",
    "is_ct_advertisement",
    "parse_ct_advertisement",
]
