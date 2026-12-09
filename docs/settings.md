# Settings and writing to the device

Which settings become controls, what the valid ranges are, and what can go
wrong when you write one.

## The rule

A setting becomes a writable entity only when **both** are true:

1. the catalogue marks it `isWritableConfigAttribute`, and
2. its key appears in `CATALOGUE_LIMITS` — a table of ranges validated against
   real hardware.

Everything else that is writable is published as a read-only sensor, created
disabled. That is not caution for its own sake: the API publishes no min/max, so
without a validated table there is nothing to stop an automation rewriting a
240 V input limit to 120 V.

## Controls shipped today

### Currents (family-independent)

| Key | Entity | Range | Step |
|---|---|---|---|
| `maximumChargingCurrentSetting` | Maximum Charging Current Setting | 0 – 200 A | 1 |
| `maximumMainsChargingCurrentSetting` | Maximum Mains Charging Current Setting | 0 – 200 A | 1 |
| `dischargeCurrentLimit` | Discharge Current Limit | 1 – 300 A | 1 |

`maximumChargingCurrentSetting` is the cap the inverter applies to charging as a
whole (mains + solar). `maximumMainsChargingCurrentSetting` is how much of it may
come from the grid — setting mains to 0 leaves solar charging untouched without
touching the output source priority.

### Battery voltages (scale with the pack)

Validated against the pack family detected from the constant-charge voltage:
29.1 V → 24 V pack, 58.4 V → 48 V pack (the two domains do not overlap). Bounds
for a 24 V pack:

| Key | Range (24 V) | Step |
|---|---|---|
| `batteryConstantChargingVoltageSetting` | 26.0 – 30.0 V | 0.1 |
| `batteryFloatChargingVoltageSetting` | 26.0 – 29.5 V | 0.1 |
| `batteryEqualizationVoltageSetting` | 27.0 – 31.0 V | 0.1 |
| `batteryRechargeVoltageSetting` | 20.0 – 27.5 V | 0.1 |
| `batteryRedischargeVoltageSetting` | 22.0 – 30.0 V | 0.1 |
| `batteryCutOffVoltageSetting` | 18.0 – 24.0 V | 0.1 |
| `lowBatteryAlarmVoltageSetting` | 18.0 – 24.0 V | 0.1 |
| `batteryOvervoltageShutdownVoltage` | 24.0 – 34.0 V | 0.1 |
| `restartVoltageAfterLowPower` | 20.0 – 28.0 V | 0.1 |
| `returnToBatteryModeVoltage` | 22.0 – 30.0 V | 0.1 |
| `returnToMainsModeVoltage` | 18.0 – 26.0 V | 0.1 |

If the pack family cannot be determined, **no** voltage control is created
rather than a default one.

AC-side settings — mains thresholds, output set voltage — are deliberately
absent. They do not scale with the pack, and a scaled bound there is exactly the
"240 V becomes 120 V" failure.

### Time windows

Two settings are text, because the device accepts only an `HH:MM~HH:MM` string:

| Key | Entity |
|---|---|
| `acChargingTime` | AC Charging Window |
| `batteryEnergyGridFeedingTime` | Grid Feed-In Window |

`00:00~00:00` means the window is off. The firmware rounds to whole hours:
`07:30~15:30` is accepted, stored, and read back as `07:00~15:00`. Nothing here
rounds it for you — what the device reports is what the entity shows.

On some models the window belongs to the logger rather than the inverter: it is
still readable and writable, but the logger acts on it on its own schedule. A
non-zero window is a second writer your automations cannot see.

## Writing from an automation

```yaml
- service: number.set_value
  target:
    entity_id: number.easun_smt_4kw_24v_wifi_maximum_mains_charging_current_setting
  data:
    value: 0
```

The device applies the value at its next poll, so read it back a few minutes
later — not immediately.

## 0 A is a real setting

0 A does not mean "do nothing", it means "charger off". With the AC input still
connected the load keeps running from the grid (bypass) while the battery is
neither charged nor discharged. That is how a tariff automation can power a load
during an expensive hour without buying energy to charge.

Two things learned on real hardware:

- **Zeroing the mains limit also zeroes the total limit.** Raising the mains
  current back to 50 A does **not** restore the total, so the pack silently
  keeps charging at 0 A into the next cheap window. Always write both
  registers, `maximumChargingCurrentSetting` and
  `maximumMainsChargingCurrentSetting`, on every transition.
- Set the current **before** closing the AC relay. Otherwise the inverter takes
  a burst at the old limit for the first seconds.

A ready-made pattern, including an EEPROM-friendly guard that only writes when
the value actually differs, is in
[automation-examples.md](automation-examples.md).

## Writes and flash wear

Every write reaches the device once and costs an EEPROM cycle. The integration
does not throttle you; the automation is the place for the budget:

- write only when the target differs from the current value,
- keep at least 20 minutes between logical changes,
- stay well under ~20 writes a day.

## Settings you cannot get at (on purpose)

| What | Why |
|---|---|
| Rated output voltage / frequency | in `CATALOGUE_FORBIDDEN_KEYS`: no entity at all |
| `batteryTypeSetting` | same — it selects the charging profile |
| `dualRemoteSwitch` | same — a remote control channel |
| `clearFaultInformation`, `clearPowerGeneration`, `controlParametersToDefaultValue` | one-shot destructive commands |
| `remoteOnOffSetting`, `remoteActivationOfTheSecondOutput` | one-shot remote triggers with no state to report |
| Any numeric setting without a validated range | see the rule above |
