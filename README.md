# Festool CT für Home Assistant

Custom Integration, die Festool-CLEANTEC-Absaugmobile (CT) mit Bluetooth lokal steuert: ein/aus,
Saugleistung, Identify und Akkustand bei Akku-Saugern (CTLC). Beliebig viele CTs.

Grundlage ist die Protokoll-Analyse in [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

Für Festool-Bluetooth-Akkus (Werkzeug läuft → Sauger an) gibt es den ESPHome-Empfänger
[`wendevlin/esphome-festool-asi`](https://github.com/wendevlin/esphome-festool-asi).

> Inoffiziell, nicht mit Festool verbunden. Protokoll per Reverse Engineering ermittelt.

## Unterstützte Geräte

- Getestet (Protokoll): **CTLC SYS I** (Akku-CT, FW `13-5-P23253`).
- Erwartet: alle Festool CT mit Bluetooth-Modul (CTL/CTM/CTLC …), die als
  `CT…` mit Service `FE39` werben. Akku-Sensoren gibt es nur für `CTLC`-Modelle.
- Nicht unterstützt: Festool-Akkus selbst (dafür ist [esphome-festool-asi](https://github.com/wendevlin/esphome-festool-asi) da).

## Installation

1. In HACS `https://github.com/wendevlin/ha-festool-ct` als „Custom repository“ (Typ Integration) hinzufügen oder
   `custom_components/festool_ct` nach `<config>/custom_components/` kopieren.
2. Home Assistant neu starten (mindestens 2026.10).
3. Ein Bluetooth-Adapter oder ein **ESPHome Bluetooth Proxy** mit aktiven
   Verbindungen muss den CT erreichen.

## Einrichten

1. CT einschalten. Er wird automatisch entdeckt (Benachrichtigung
   „Neues Gerät gefunden“), sonst *Einstellungen → Geräte & Dienste →
   Integration hinzufügen → Festool CT*.
2. **Bluetooth-Taste `((•))` am CT 3 s halten**, bis die LED schnell blau blinkt
   (App-Modus, 60 s), dann im Dialog bestätigen. HA koppelt sich (Just Works).
3. Danach ist keine Taste mehr nötig: HA hält die Verbindung dauerhaft und
   verbindet sich nach jedem Einschalten des CT von selbst neu.

Mehrere CTs: einfach für jeden CT erneut hinzufügen (ein Config-Eintrag pro CT).

## Optionen

| Option | Default | Bedeutung |
|---|---|---|
| Intervall für Akkustand (min) | 0 (aus) | Der CT sendet seinen Akkustand nur in seinen Advertisements (nach dem Einschalten oder nach einem Verbindungsabbruch). Mit Intervall trennt HA die Verbindung kurz, **nur wenn der Motor aus ist**, damit der CT neu wirbt; danach wird sofort neu verbunden. |

## Entitäten

| Entität | Typ | Beschreibung |
|---|---|---|
| `switch.<ct>` | Switch | Motor ein/aus (FMP `F2 03`, power 1/3) |
| `number.<ct>_saugleistung` | Number 20–100 % | Saugleistung (Befehl im Spec als *ungetestet* markiert) |
| `button.<ct>_identify` | Button | LED leuchtet ~10 s dauerhaft |
| `sensor.<ct>_akku_1/2` | Sensor % | Akkustand der beiden 18-V-Akkus (nur CTLC; Wert bleibt nach Neustart erhalten) |

## Datenaktualisierung

- Push: Antworten und spontane Events des CT (Notify auf `3734fe02`).
- Alle 30 s eine Zustandsabfrage (Handshake), die gleichzeitig die Verbindung
  prüft. Bei Abbruch werden die Steuer-Entitäten `unavailable`; jedes
  Advertisement des CT löst sofort einen Reconnect aus.
- Akkustand: aus den Herstellerdaten der Advertisements (Bytes 8/9).

## Beispiele

Sauger mit einem Werkzeug-Steckdosen-Leistungsmesser koppeln:

```yaml
automation:
  - alias: Absaugung mit Kreissäge
    triggers:
      - trigger: numeric_state
        entity_id: sensor.saege_leistung
        above: 50
        id: "on"
      - trigger: numeric_state
        entity_id: sensor.saege_leistung
        below: 10
        for: "00:00:05"
        id: "off"
    actions:
      - action: "switch.turn_{{ trigger.id }}"
        target:
          entity_id: switch.ctlc_sys_i_12345678
```

Mit dem [ESPHome-Empfänger](https://github.com/wendevlin/esphome-festool-asi) (Akku-Werkzeug läuft → CT an; Entity-ID aus der Beispielkonfiguration):

```yaml
automation:
  - alias: CT folgt Akku-Werkzeug
    triggers:
      - trigger: state
        entity_id: binary_sensor.festool_asi_werkzeug_lauft
    actions:
      - action: "switch.turn_{{ trigger.to_state.state }}"
        target:
          entity_id: switch.ctlc_sys_i_12345678
```

## Bekannte Einschränkungen

- **Akkustand**: Die Bedeutung der Bytes 8/9 der Herstellerdaten ist nicht
  verifiziert (Spec: „possibly the SoC“). Der Wert kommt nur bei Advertisements.
  Die Diagnose-Datei enthält alle Telemetrie-Rohdaten, um das weiter zu klären.
- **Saugleistung** ist laut Spec ungetestet; ein/aus und Identify sind verifiziert.
- **Bond pro Adapter**: Die Kopplung liegt im Adapter/Proxy, der gekoppelt hat.
  Mit mehreren Proxys kann HA über einen Proxy ohne Bond verbinden → dann
  „Neu authentifizieren“ (Re-Pairing im App-Modus) oder den CT näher an einen
  Proxy stellen.
- Pro CT ist nur eine aktive Verbindung möglich: Die Festool-App und HA
  schließen sich gegenseitig aus.
- Power-Wert `2` (vermutlich „Auto“) wird als „aus“ angezeigt.

## Fehlerbehebung

- *Keine Verbindung / unavailable*: CT ein- und ausschalten; er wirbt nach dem
  Einschalten ~15 s. Prüfen, ob ein Adapter mit freien Verbindungs-Slots in
  Reichweite ist (Bluetooth-Integration → Adapter).
- *„… muss neu gekoppelt werden“ / Reparatur-Hinweis*: App-Modus aktivieren
  (3 s halten) und den Reauth-Dialog bestätigen.
- Debug-Logs: `custom_components.festool_ct: debug` im Logger.

## Entfernen

*Einstellungen → Geräte & Dienste → Festool CT → Löschen*. Den Bond im
Adapter ggf. per `bluetoothctl remove <MAC>` löschen; der CT vergisst ihn beim
nächsten Pairing im App-Modus.

## Entwicklung

```bash
uv venv -p 3.14 && uv pip install pytest-homeassistant-custom-component mypy ruff pytest-cov
pytest tests --cov
mypy
ruff check . && ruff format --check .
```

Die Protokoll-Library liegt in `custom_components/festool_ct/api/` und hat
keine HA-Imports; für eine Core-Einreichung (Platinum-Regel
*dependency-transparency*) müsste sie als eigenes PyPI-Paket veröffentlicht
werden.

## Lizenz

Apache-2.0, siehe [LICENSE](LICENSE).
