# Installation

## Requirements

| | |
|---|---|
| Home Assistant | 2023.6 or newer (2026.11+ for the Marketplace) |
| Account | active at [solar.siseli.com](https://solar.siseli.com) |
| Network | HA must reach `https://solar.siseli.com` |
| Station ID | numeric `stationId` (18 digits here) — not the inverter serial, not the dongle id |

## Marketplace (HA 2026.11+)

1. **Settings → Marketplace**.
2. **Add from link** → `augustynski-lukasz/solar-of-things-ha`.
   HA asks you to connect GitHub once; that is a read-only sign-in.
3. Open **Solar of Things** → **Install**. The setup screen opens straight away;
   a first install needs no restart.

Updates appear under **Settings → Updates**; after one, HA offers a restart.

## HACS (HA 2026.10 and older)

1. HACS → **Integrations** → **⋮** → **Custom repositories**.
2. Add `https://github.com/augustynski-lukasz/solar-of-things-ha`, category
   **Integration**.
3. Download **Solar of Things**, restart Home Assistant.

An existing HACS install migrates to the Marketplace on upgrade to 2026.11.

## Manual

1. Download the latest release ZIP.
2. Copy the `solar_of_things` folder to
   `/config/custom_components/solar_of_things/`.
3. Restart Home Assistant.

## Configuration

1. **Settings → Devices & Services → + Add Integration → Solar of Things**.
2. Choose **User ID + Password** and fill in:

   | Field | Required | Notes |
   |---|---|---|
   | User ID | yes | your portal login |
   | Password | yes | |
   | Station ID | optional | leave blank and pick from the list; if typed, it is the numeric `stationId` |
   | Device ID | optional | blank = every device under the station |
   | Time zone | optional | IANA name; defaults to `Asia/Manila` |

3. **Submit**. The integration logs in, discovers devices and creates entities.

An **IOT token** mode exists for setups that prefer not to store a password;
tokens expire and must be re-entered.

## Verifying

Settings → Devices & Services → **Solar of Things**: devices, sensors and
controls should be listed. On the entity side, expect no `unavailable` and no
`unknown` once the first poll completes — data normally appears within ~3
minutes, and `/api/config` may report `RUNNING` later than that while other
integrations start.

## Upgrading

- **Marketplace/HACS**: update, restart when prompted.
- **Manual**: replace the folder, restart. A reload of the config entry is *not*
  enough — see [development.md](development.md#deploying-into-home-assistant-os).

After a version that changes entity creation, a clean rebuild is the honest
check: stop core, delete the entry's entities and device, start core, and
confirm the counts in [entities.md](entities.md).

## Uninstalling

Remove the integration from **Settings → Devices & Services**. Entities and
their statistics stay in the recorder until you delete them; use
**Developer Tools → Statistics** if you want them gone.
