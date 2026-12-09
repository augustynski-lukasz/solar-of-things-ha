# Troubleshooting

Symptoms first, causes second. Most "the integration is broken" reports here
turn out to be one of five things.

## A sensor is `unknown`

| Check | What it means |
|---|---|
| Does the entity exist in the portal? | if the app does not show it either, the device does not report it — nothing to fix |
| Is it a reading the device writes only on change? | `PV Power` and `Battery Capacity` do this; the integration keeps the last value and fills gaps from the live snapshot, so `unknown` means it has never seen one |
| Is it a *setting* without a validated range? | it is created **disabled** and read-only on purpose |
| Was the entity created before a refactor? | an orphan row from an older version stays in the registry; see "Orphan entities" |

`unknown` right after a restart is normal: the first poll takes a few minutes
(the coordinator starts in the background and does not block setup).

## An entity is `unavailable`

- The coordinator failed its last poll (portal down, token expired, network).
  `unavailable` is the honest state here — the integration does not fake the
  last value forever.
- If it lasts, check the token: an expired refresh token now raises
  `ConfigEntryAuthFailed`, so Home Assistant shows its own **Reauthenticate**
  prompt on the integration card — use that rather than deleting the entry.
- A `429` backs off and retries by itself; `retry after Ns` in the log is the
  server's own instruction, not an error.

## A reading is missing entirely

The capability probe removes attributes the device never reports. On the
reference inverter that is `pv2Current`, `pv2Power`, `pv2Voltage`,
`pv2Temperature`, `dcRectificationTemperature` and the `tqf*` counters — the
model has one MPPT and no BMS.

New model, new gaps: compare
`GET /apis/device/query/attribute/group?deviceId=...` (the catalogue) with
`GET /apis/deviceState/simple/state/latest/v1?deviceId=...` (what the unit
sends). Anything in the second but not the first can never render; anything in
the first but not the second is a field this unit does not produce.

## The entity name does not match the app

Catalogue entities use the vendor's `nameDisplay` verbatim. If a name differs,
something is still applying a translation key: that is only correct for the six
legacy derived keys. Check `sensor.py::_attr_translation_key`, which must be
`None` for anything with a `source` in its definition.

## A control does not exist for a setting the app shows

By design: a writable setting becomes a control only when its key has a
validated range in `CATALOGUE_LIMITS` (or is a known enum). Everything else is a
disabled read-only sensor. Adding a control means adding a validated range —
never removing the check.

## I changed a value and the entity did not move

The device applies a write at its next poll. Read it back a few minutes later,
not immediately. If it still reads the old value after two polls, the write was
rejected: the portal answers `70134 Config attribute not exists` when a read key
was used where a config key is required.

## Orphan entities

An entity from an older version that the code no longer creates cannot simply be
deleted: `config/entity_registry/remove` reports `success: true` and the row
survives while the platform is loaded. Two reliable moves:

1. remove the code path that creates it, restart, then remove the row — the
   registry only lets go of what nothing recreates;
2. or disable it (`disabled_by: user`), which drops it from the state machine
   immediately.

Never edit `.storage/core.entity_registry` with Home Assistant stopped on HAOS:
the supervisor rewrites the file from its own state and the rows come back with
a fresh `created_at`.

## Debug logging

```yaml
logger:
  logs:
    custom_components.solar_of_things: debug
```

On HAOS there is no `home-assistant.log`: read `docker logs homeassistant` on
the host, or the log viewer. Keep `logger: default:` at `critical` and raise it
per integration — a global `critical` hides every message, including this one.

## Nothing in the log at all

A known trap on this installation: `logger: default: critical` produces no
output whatsoever, so an "empty log" is a configuration symptom, not a healthy
integration. Set the level for `custom_components.solar_of_things` explicitly.

## Setup takes minutes

The integration prefetches the catalogue and the settings cache, creates the
entities, then polls in the background. Data appears within ~3 minutes on a
Raspberry-class host; `RUNNING` may take longer because other integrations are
still starting. Do not judge a fresh start before `RUNNING`.
