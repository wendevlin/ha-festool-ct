# Changelog

A release is created automatically when the version in
`custom_components/festool_ct/manifest.json` changes on `main`; its notes are the matching
section below.

## 0.2.1

> [!WARNING]
> Alpha and AI-generated, not tested on real hardware yet. See the README.

### Fixes

- **CT behind an ESPHome Bluetooth proxy asked to be paired again after every reconnect.** The
  proxy does not encrypt the link to a bonded device on its own (BlueZ does), so the CT refused
  the connection and Home Assistant took that as a lost bond. The integration now asks the proxy
  to encrypt with the stored bond first and only starts a re-pairing if that fails.

## 0.2.0

> [!WARNING]
> Alpha and AI-generated, not tested on real hardware yet. See the README.

### What's new

- **Setup waits for the CT.** Adding the integration no longer aborts at once with "No Festool CT
  found" when Home Assistant has not heard the CT recently. The dialog now asks you to hold the
  CT's Bluetooth button and waits up to 60 s for it, with the option to search again.
  Re-authentication works the same way.
- README translated to English, alpha / AI-generated notice added.
- Brand icon for Home Assistant.

First tagged release. Requires Home Assistant 2026.10 or newer.
