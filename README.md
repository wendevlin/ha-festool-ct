# Festool CT for Home Assistant

> [!CAUTION]
> **Archived, not maintained.** This integration never worked on real hardware: pairing
> succeeded, but behind an ESPHome Bluetooth proxy the CT refused every reconnection and asked to
> be paired again, and the permanent connection attempts blocked the proxy for other devices.
> It was never tried with a local BlueZ adapter. Controlling the CT moves to an ESPHome component
> in [`wendevlin/esphome-festool-asi`](https://github.com/wendevlin/esphome-festool-asi), where
> the ESP32 holds the connection itself. The protocol notes in
> [`docs/PROTOCOL.md`](docs/PROTOCOL.md) stay valid.

Custom integration that controls Festool CLEANTEC dust extractors (CT) with Bluetooth locally:
on/off, suction power, identify, and the battery levels of cordless models (CTLC). Any number of
CTs is supported.

It is based on the protocol analysis in [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

For Festool Bluetooth batteries (tool running → vacuum on) there is the ESPHome receiver
[`wendevlin/esphome-festool-asi`](https://github.com/wendevlin/esphome-festool-asi).

> [!WARNING]
> **Alpha.** This project is at an early stage and has not been tested on real hardware yet.
> Expect bugs and breaking changes.
>
> **AI-generated.** The code and documentation were largely written by an AI (Claude). Check the
> code before you rely on it.
>
> Unofficial and not affiliated with Festool. The protocol was reverse engineered.

## Supported devices

- Tested (protocol level): **CTLC SYS I** (cordless CT, firmware `13-5-P23253`).
- Expected to work: every Festool CT with a Bluetooth module (CTL/CTM/CTLC …) that advertises as
  `CT…` with service `FE39`. Battery sensors are only created for `CTLC` models.
- Not supported: Festool batteries themselves (use
  [esphome-festool-asi](https://github.com/wendevlin/esphome-festool-asi) for those).

## Installation

1. In HACS, add `https://github.com/wendevlin/ha-festool-ct` as a custom repository (type
   Integration), or copy `custom_components/festool_ct` to `<config>/custom_components/`.
2. Restart Home Assistant (2026.10 or newer).
3. A Bluetooth adapter or an **ESPHome Bluetooth proxy** with active connections must be in range
   of the CT.

## Setup

1. Switch the CT on. It is discovered automatically ("New device found"); otherwise go to
   *Settings → Devices & services → Add integration → Festool CT*. If Home Assistant has not
   heard the CT recently, the dialog waits up to 60 s for it: hold the Bluetooth button now
   (step 2).
2. **Hold the Bluetooth button `((•))` on the CT for 3 s** until the LED blinks blue quickly
   (app mode, 60 s), then confirm the dialog. Home Assistant pairs with the CT (Just Works).
3. No button press is needed after that: Home Assistant keeps the connection up and reconnects
   by itself every time the CT is switched on.

Several CTs: add the integration once per CT (one config entry per CT).

## Options

| Option | Default | Meaning |
|---|---|---|
| Battery refresh interval (min) | 0 (off) | The CT only sends its battery levels in its advertisements (after power-on or after a disconnect). With an interval set, Home Assistant briefly drops the connection, **only while the motor is off**, so that the CT advertises again, and reconnects right away. |

## Entities

| Entity | Type | Description |
|---|---|---|
| `switch.<ct>` | Switch | Motor on/off (FMP `F2 03`, power 1/3) |
| `number.<ct>_suction_power` | Number 20–100 % | Suction power (the command is marked *untested* in the spec) |
| `button.<ct>_identify` | Button | LED stays lit for ~10 s |
| `sensor.<ct>_battery_1/2` | Sensor % | Levels of the two 18 V batteries (CTLC only; the value is kept across restarts) |

## Data updates

- Push: responses and spontaneous events from the CT (notifications on `3734fe02`).
- A state query (handshake) every 30 s, which also checks the connection. When the link drops,
  the control entities become `unavailable`; every advertisement from the CT triggers an
  immediate reconnect.
- Battery levels: from the manufacturer data in the advertisements (bytes 8/9).

## Examples

Run the extractor with a tool on a power-metering plug:

```yaml
automation:
  - alias: Dust extraction for the circular saw
    triggers:
      - trigger: numeric_state
        entity_id: sensor.saw_power
        above: 50
        id: "on"
      - trigger: numeric_state
        entity_id: sensor.saw_power
        below: 10
        for: "00:00:05"
        id: "off"
    actions:
      - action: "switch.turn_{{ trigger.id }}"
        target:
          entity_id: switch.ctlc_sys_i_12345678
```

With the [ESPHome receiver](https://github.com/wendevlin/esphome-festool-asi) (cordless tool
running → CT on; entity ID from its example configuration):

```yaml
automation:
  - alias: CT follows cordless tool
    triggers:
      - trigger: state
        entity_id: binary_sensor.festool_asi_tool_running
    actions:
      - action: "switch.turn_{{ trigger.to_state.state }}"
        target:
          entity_id: switch.ctlc_sys_i_12345678
```

## Known limitations

- **Battery level**: the meaning of manufacturer data bytes 8/9 is not verified (spec: "possibly
  the SoC"). The value only arrives with advertisements. The diagnostics file contains the raw
  telemetry to help clarify this.
- **Suction power** is untested according to the spec; on/off and identify are verified.
- **Bond per adapter**: the pairing is stored in the adapter or proxy that paired. With several
  proxies, Home Assistant may connect through a proxy without the bond; then re-authenticate
  (re-pair in app mode) or move the CT closer to one proxy.
- The CT accepts only one active connection: the Festool app and Home Assistant exclude each
  other.
- Power value `2` (probably "auto") is shown as off.

## Troubleshooting

- *No connection / unavailable*: switch the CT off and on; it advertises for ~15 s after
  power-on. Check that an adapter with free connection slots is in range (Bluetooth integration →
  adapters).
- *"… needs to be paired again" / repair issue*: enable app mode (hold for 3 s) and confirm the
  re-authentication dialog.
- Debug logs: set `custom_components.festool_ct: debug` in the logger.

## Removal

*Settings → Devices & services → Festool CT → Delete*. Remove the bond from the adapter with
`bluetoothctl remove <MAC>` if needed; the CT forgets it at the next pairing in app mode.

## Development

```bash
uv venv -p 3.14 && uv pip install pytest-homeassistant-custom-component mypy ruff pytest-cov
pytest tests --cov
mypy
ruff check . && ruff format --check .
```

The protocol library lives in `custom_components/festool_ct/api/` and has no Home Assistant
imports. For a core submission (Platinum rule *dependency-transparency*) it would have to be
published as its own PyPI package.

## License

Apache-2.0, see [LICENSE](LICENSE).
