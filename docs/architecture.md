# Architecture

How the integration is put together, and why it looks the way it does.

## The shape of the problem

The vendor portal (`solar.siseli.com`) owns the protocol. Nothing useful is
documented; every field, unit and allowed value has to be read from the API the
portal itself calls. The integration therefore treats the vendor's **attribute
catalogue** as the source of truth and asks the *device* what it actually
reports, instead of carrying hand-written tables per inverter model.

```
config entry (user/password/station/timezone)
        │
        ├── login ────────────────► accessToken + refreshToken
        │
        ├── device export ────────► deviceId(s) under the station
        ├── identity ─────────────► /device/details (serial, manufacturer, kW)
        │
        └── SolarOfThingsDataUpdateCoordinator (5 min)
                 │
                 ├── catalogue  /device/query/attribute/group   (cached ~24 h)
                 ├── probe      /deviceState/.../state/latest    (what this unit sends)
                 ├── readings   /deviceState/.../history/v1      (time series)
                 ├── settings   /remote/device/configs/cache/get
                 └── energy     /deviceState/.../energy/flow/v1  (fallback + PV string split)
```

## Three layers, in order of authority

1. **Catalogue** — decides *which* entities exist. 269 attributes for a typical
   inverter, each flagged `isStateAttribute` (reading), `isConfigAttribute`
   (setting), `isWritableConfigAttribute` (writable), and carrying `unit`,
   `enumValues` and a `renderIn` display mask.
2. **Capability probe** — decides which of those this *particular* unit reports.
   A key the device never sends (this model has one MPPT, so `pv2Voltage`,
   `pv2Current`, `pv2Power`, `pv2Temperature`, `dcRectificationTemperature` and
   the `tqf*` counters) would otherwise sit `unknown` forever.
3. **Derived specs** (`attributes.derived_specs()`) — the six readings the
   portal calculates rather than measures (`pvInputPower`,
   `acOutputActivePower`, `batteryPower`, `batterySOC`, `gridPower`,
   `loadPower`), plus an optional set (per-string PV, feed-in) created only when
   the probe says the unit reports the fields they are built from. They cannot
   come from the catalogue — no such attribute exists — so they are described by
   `DERIVED_READINGS` / `OPTIONAL_READINGS` in `const.py`.
   `station_specs()` covers the station summaries the same way, from
   `STATION_READINGS`.

## Discovery rules (`api/catalogue.py`)

| Rule | Effect |
|---|---|
| `isStateAttribute` + unit | sensor with that unit and the matching device class |
| `isStateAttribute` + `enumValues` | enum sensor carrying the vendor labels |
| `isStateAttribute`, no unit | plain numeric or string sensor (flags, modes, versions, counters) |
| `isConfigAttribute` + writable **and** key in `CATALOGUE_LIMITS` | `number`, `select`, `switch` or `text` control |
| writable but no validated range | read-only sensor, created **disabled** |
| `renderIn` without the Effects bit (`1`) for readings, the Device Settings bit (`65536`) for settings | skipped entirely (`renderIn == 0` = shown nowhere) |
| key in `CATALOGUE_SKIP_KEYS` | never published (one-shot commands, remote triggers) |
| group `BMS Status`, prefix `tqf` | created disabled |

The catalogue is parsed and classified by pure functions with no Home Assistant
imports, so the whole rule set is unit-tested against a captured payload.

## Data flow per poll

1. `_ensure_token_valid()` refreshes the access token five minutes before expiry.
2. The time-series request asks only for samples **newer than the last one**
   (`fromTime`), at most `count: 50`. The device samples roughly every six
   minutes, so most polls return one row.
3. Values are merged **sticky**: a key missing from this response keeps its
   previous value. Without that, the sparsest fields (`pvPower`,
   `batteryCapacity`, written only when they change) would flip to `unknown`
   between samples.
4. Anything still missing is filled from the live snapshot
   (`state/latest`), which always carries the current value.
5. If the returned sample timestamp equals the last published one, the cycle is
   skipped: the readings are identical, only the settings cache is refreshed.

## Entities

Platforms are created from the catalogue: `sensor`, `number`, `select`,
`switch`, `text`. A typical HPVINV08 installation ends up with **170 entities**
— 139 sensors, 10 numbers, 5 selects, 14 switches and 2 texts — with none
`unknown` and none `unavailable`.

Entity names follow the vendor's `nameDisplay`, so the entity list can be
compared line by line with the app. Translation keys apply only to the legacy
keys; applying them to catalogue keys renamed "AC input voltage" back to the
old "Grid Voltage".

## What the integration deliberately does not do

- No cloud-independent path: every byte comes from the vendor API.
- No raw command exposure: a setting without a validated range never becomes a
  control.
- No write on a schedule: writes happen only when a user or an automation asks.
- No filtering of slow fields: a reading the portal shows is published even if
  it only changes once a day.
