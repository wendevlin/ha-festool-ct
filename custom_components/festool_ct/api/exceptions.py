"""Exceptions of the Festool Bluetooth library."""


class FestoolError(Exception):
    """Base class for all Festool errors."""


class FestoolConnectionError(FestoolError):
    """The device could not be reached or the link dropped."""


class FestoolAuthenticationError(FestoolConnectionError):
    """The device refused us because the bond is missing or invalid."""


class FestoolTimeoutError(FestoolError):
    """The device did not answer in time."""


class FestoolProtocolError(FestoolError):
    """A frame could not be decoded."""
