# Automation and dashboard examples

Entity ids below use `<device>` for the integration's device slug (for example
`easun_smt_4kw_24v_wifi`). Everything here was exercised on real hardware.

## Energy Dashboard

| Slot | Entity |
|---|---|
| Solar production | `sensor.<device>_pv_input_power` |
| Grid consumption | `sensor.<device>_grid_import_power` |
| Return to grid | `sensor.<device>_grid_feed_in_power` |
| Battery charge | the charging energy sensor you built from `battery_power` |
| Battery discharge | the discharging energy sensor |

The device reports battery **power**, not energy, and its sign convention is
`positive = charging` on this integration. Build the two directions with
`max(0, p)` / `max(0, -p)` templates and a Riemann integral, or the dashboard
shows an inverted battery.

## Low battery alert

```yaml
- alias: "Solar — low battery"
  trigger:
    - platform: numeric_state
      entity_id: sensor.<device>_battery_voltage
      below: 25.0
      for: "00:10:00"
  action:
    - service: notify.mobile_app
      data:
        title: "Battery low"
        message: >-
          {{ states('sensor.<device>_battery_voltage') }} V,
          {{ states('sensor.<device>_battery_state_of_charge') }} %
```

Voltage, not SOC: the percentage comes from the device and on some firmware is
simply wrong (100 % at 24.9 V under load was observed here).

## Cheap hours: charge, expensive hours: bypass

The pattern that makes a tariff automation safe. Two registers matter:

- `number.<device>_maximum_mains_charging_current_setting` — how much may come
  from the grid,
- `number.<device>_maximum_charging_current_setting` — the total cap.

**Zeroing the mains limit also zeroes the total**, and raising mains back does
not restore it, so a transition must write **both**. Opening the AC relay with
the current at 0 leaves the load running from the grid (bypass) while the pack
is untouched.

```yaml
- alias: "Battery: cheap hours"
  trigger:
    - platform: time
      at: "13:00:00"
    - platform: homeassistant
      event: start
  action:
    - choose:
        - conditions: "{{ states('number.<device>_maximum_charging_current_setting')|float(-1) != 50 }}"
          sequence:
            - service: number.set_value
              target:
                entity_id: number.<device>_maximum_charging_current_setting
              data: { value: 50 }
    - choose:
        - conditions: "{{ states('number.<device>_maximum_mains_charging_current_setting')|float(-1) != 50 }}"
          sequence:
            - service: number.set_value
              target:
                entity_id: number.<device>_maximum_mains_charging_current_setting
              data: { value: 50 }
    - service: switch.turn_on
      target:
        entity_id: switch.<ac_relay>
```

The `choose` guards are not cosmetic: without them a five-minute loop writes the
same value on every tick and burns an EEPROM cycle each time.

The mirror image for an expensive hour — keep the load powered, stop the
charging:

```yaml
    - service: number.set_value          # 0 A FIRST
      target:
        entity_id: number.<device>_maximum_mains_charging_current_setting
      data: { value: 0 }
    - service: switch.turn_on            # then close the relay
      target:
        entity_id: switch.<ac_relay>
```

Order matters: closing the relay first lets the inverter take a burst at the old
limit for a few seconds.

## A voltage floor that does not oscillate

A single threshold at the level the load pulls the reading to becomes a
thermostat: the guard trips on the sag, charging lifts the reading, the guard
releases, the load pulls it down again. It looks exactly like "the tariff logic
charged at peak" in the history.

Give the guard a band and a dwell time, and prefer the bypass above:

```yaml
condition: "{{ states('sensor.<device>_battery_voltage')|float(26) < 24.6 }}"
mode: single
max_exceeded: silent
```

with the relay only released again when the voltage is above 25.8 V and at least
20 minutes have passed.

Before moving the threshold: measure the sag. A drop of ~1.3–1.6 V at ~20 A is
~70 mΩ of cable and fuses, not an empty pack — check the battery posts with a
multimeter under the same load.

## Dashboard: status

```yaml
type: entities
title: Solar
entities:
  - entity: sensor.<device>_pv_power
    name: PV
  - entity: sensor.<device>_load_power
    name: Load
  - entity: sensor.<device>_battery_voltage
  - entity: sensor.<device>_battery_state_of_charge
  - entity: sensor.<device>_ac_input_voltage
    name: Grid
```

## Dashboard: controls

```yaml
type: entities
title: Inverter
entities:
  - entity: number.<device>_maximum_charging_current_setting
  - entity: number.<device>_maximum_mains_charging_current_setting
  - entity: select.<device>_output_source_priority_setting
  - entity: select.<device>_charger_priority_setting
  - entity: text.<device>_ac_charging_window
```

## Reading a control's history

Settings never appear in the vendor's time series, so their history is Home
Assistant's recorder on the entity itself. That is enough for "who set this to
0 A and when"; it is not a device-side audit log.
