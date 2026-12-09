# Entities

What the integration creates, and how to find what you are looking for.

## Reading entities (sensors)

One entity per attribute the catalogue marks as a reading **and** the device
actually reports. Three shapes:

| Shape | Example | Notes |
|---|---|---|
| Numeric with unit | `Battery Voltage`, `PV Power` | unit and device class come from the catalogue's unit tag |
| Enum with labels | `Working Mode` → `Battery Mode`, `Battery Status` → `Discharge` | labels are the vendor's own; values are never shown as raw codes |
| Plain value | `Device Type` → `HPVINV08`, `Software Version` → `20.05`, `Battery Number In Series` → `2.0` | for flags, modes, versions and counters that carry no unit |

Derived readings the portal calculates rather than measures are kept too:
`PV Input Power`, `AC Output Power`, `Battery Power`, `Battery State of Charge`,
`Grid Power`, `Load Power`.

## Control entities

Only settings whose key appears in `CATALOGUE_LIMITS` (with a validated range)
become controls. Today that is the current limits:

| Entity | Range | Step |
|---|---|---|
| `Maximum Charging Current Setting` | 0 – 200 A | 1 |
| `Maximum Mains Charging Current Setting` | 0 – 200 A | 1 |
| `Discharge Current Limit` | 1 – 300 A | 1 |

Battery-voltage settings are validated against the pack family detected from
the constant-charge voltage (29.1 V → 24 V pack, 58.4 V → 48 V pack; the bounds
scale, and an unknown family means no voltage control at all). AC-side settings
— mains thresholds, output set voltage — are never writable: a pack-scaled bound
there is exactly the "240 V becomes 120 V" failure.

Every other writable setting is published as a **read-only sensor, disabled by
default**. That is deliberate: the API publishes no min/max, so a firmware we
have never seen cannot grow a control nobody validated. Enable one in the UI if
you want to watch it.

### Enum controls

Settings with a fixed list of values become `select` (three or more options) or
`switch` (two options), carrying the vendor's labels. Typical ones: output source
priority, charger priority, grid working range, buzzer, backlight.

Four of these controls change hardware behaviour rather than a preference. They
exist because the portal shows them, but treat them as commissioning settings,
not as something an automation should touch:

| Entity | What it changes |
|---|---|
| `select.…_rated_voltage_setting` | rated output voltage (230 V here) |
| `switch.…_rated_frequency_setting` | rated output frequency |
| `select.…_battery_type_setting` | the charging profile (`USE` = user-defined here) |
| `switch.…_dual_remote_switch` | the vendor's parallel/remote switch, which this model does not support |

A wrong value in the first two can damage connected equipment, and the third
changes how the pack is charged. They are writable because the catalogue marks
them writable — there is no allow-list in front of enum settings.

Two settings are text, because the device accepts only an `HH:MM~HH:MM` string:

- `AC Charging Window` (`acChargingTime`)
- `Grid Feed-In Window` (`batteryEnergyGridFeedingTime`)

`00:00~00:00` means the window is switched off, which is also how the app shows
a disabled one.

## Disabled by default

| What | Why |
|---|---|
| Group `BMS Status` | only exists when a BMS is actually wired; 39 permanently empty entities are noise |
| Keys prefixed `tqf` | per-cell and fault counters from another device family |
| Settings without a validated range | see above |

They exist in the registry (so you can enable them) but do not clutter the UI.

## Where entity names come from

The vendor's `nameDisplay`, verbatim, including its capitalisation and its
grammar ("AC input voltage", "Max. Temperature"). That is the whole point: the
entity list and the portal can be compared without a translation table.

## Typical counts (HPVINV08, one MPPT, no BMS)

| Platform | Count |
|---|---|
| `sensor` | 139 |
| `number` | 10 |
| `select` | 5 |
| `switch` | 14 |
| `text` | 2 |
| **total** | **170** |

A different model will produce a different set — that is the design, not a
regression. After a clean rebuild expect `unavailable: 0`, `unknown: 0`.

## Entities you will not find, and why

| Missing | Reason |
|---|---|
| `PV2 …` (current, power, voltage, temperature) | the device never reports them; the capability probe removes them |
| `DC Rectification Temperature` | same |
| `tqf…` counters | same family gap, created disabled when present |
| `Parallel Mode Setting` as a control | visible in the app but has no validated range here, so it stays a disabled read-only sensor |
| `Clear fault information`, `Remote on/off` and friends | one-shot commands in `CATALOGUE_SKIP_KEYS` — no safe entity shape, an accidental tap would fire them |
