"""Constants for the Festool CT integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "festool_ct"
MANUFACTURER: Final = "Festool"

CONF_BATTERY_REFRESH: Final = "battery_refresh_minutes"
DEFAULT_BATTERY_REFRESH: Final = 0

UPDATE_INTERVAL: Final = timedelta(seconds=30)

# Connect only if the CT advertised this recently; it is silent while it is off
# and while connected, so an old advertisement means it is gone.
ADVERTISEMENT_MAX_AGE: Final = 30.0

# Pause after this many failed connection attempts in a row.
CONNECT_FAILURES_BEFORE_BACKOFF: Final = 5
CONNECT_BACKOFF_SECONDS: Final = 300.0
# How long the config flow waits for a CT to advertise (app mode lasts 60 s).
SCAN_TIMEOUT: Final = 60
