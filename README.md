# ☀️ Solar of Things — Home Assistant Integration

<p align="center">
  <a href="https://github.com/augustynski-lukasz/solar-of-things-ha/releases/latest">
    <img src="https://img.shields.io/github/v/release/augustynski-lukasz/solar-of-things-ha?style=for-the-badge&label=Latest%20Release&color=orange" alt="Latest Release">
  </a>
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=augustynski-lukasz&repository=solar-of-things-ha&category=integration">
    <img src="https://img.shields.io/badge/HA%20Marketplace-custom%20repository-41BDF5.svg?style=for-the-badge" alt="Home Assistant Marketplace">
  </a>
  <a href="https://www.home-assistant.io/">
    <img src="https://img.shields.io/badge/Home%20Assistant-2026.6%2B-41BDF5?style=for-the-badge&logo=home-assistant" alt="Home Assistant">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/github/license/augustynski-lukasz/solar-of-things-ha?style=for-the-badge" alt="MIT License">
  </a>
</p>

<p align="center">
  <strong>Monitor and control your Siseli-connected solar inverter from Home Assistant.</strong><br>
  Readings, settings and energy statistics — from the same API the vendor portal uses.
</p>

---

> ## This is a fork
>
> This repository is a fork of
> **[Conexo-Casa/solar-of-things-ha](https://github.com/Conexo-Casa/solar-of-things-ha)**,
> maintained by [@augustynski-lukasz](https://github.com/augustynski-lukasz). Upstream wrote
> the integration and does the hard part — it speaks the Siseli cloud API. Everything below
> is what running it on real hardware for a winter taught us, and the fixes are offered back
> upstream as pull requests.
>
> **Why the fork exists.** The machine here is an **EASUN SMT-4KW-24V-WIFI** (RWB1 logger,
> gather protocol 36) with a **250 Ah LiFePO4** bank, managed around a Polish G13
> time-of-use tariff — charge from the grid only in the cheap window, discharge in both
> peaks, never let the BMS cut off first. That is a harder job than "show me the readings",
> and it exposed things upstream does not do:
>
> - **Entities come from the device's own catalogue** — 269 attributes, filtered by what the
>   portal actually displays (`renderIn`), labelled with the vendor's names. Unit-less
>   readings (Mode, Battery Status, Device Type, Grid Connection Sign) used to be dropped
>   entirely; here they are sensors. Settings the app hides never become controls.
> - **The device card tells the truth** — manufacturer, serial number and rated power come
>   from the portal's own device card instead of "Siseli" and a serial glued together from
>   the dongle id.
> - **A transport with a policy** — 429 honours `Retry-After`, 502–504 are retried,
>   connection errors do not end a poll, an expired token raises `ConfigEntryAuthFailed`
>   (Home Assistant starts its own reauth prompt), and a settings write is **never**
>   retried, because the endpoint has no idempotency key.
> - **The time-series window starts at the last sample** instead of re-reading an hour every
>   poll, and a key the device writes only on change (`pvPower`, `batteryCapacity`) is
>   filled from the live snapshot instead of going `unknown`.
> - **Summary sensors skip the portal's padded months**, which used to read 0 kWh for months
>   the station never recorded.
> - **A tested API layer** — `api/` is free of Home Assistant imports, and 200+ offline
>   tests run without hardware, network or a running instance.
>
> Install it exactly as you would upstream, just with this repository's path (below). If you
> want the original, unmodified integration, use upstream — both work against the same
> portal.

## What this is

Home Assistant talks to the Siseli portal (`solar.siseli.com`), which owns the
protocol for these inverters. The integration asks the portal for the device's
**attribute catalogue** and builds entities from it, so a model is supported
because the device reports a field — not because someone hand-wrote a table for
it.

That design decision has consequences worth knowing before you install:

- the entity list **mirrors the vendor app**, names included, so the two can be
  compared line by line;
- a reading the device never produces is not created (no permanently `unknown`
  entities);
- a setting becomes a control only when its range has been validated on real
  hardware — everything else stays read-only and disabled.

## Features

| | |
|---|---|
| 🔍 **Catalogue-driven discovery** | entities come from the device's own attribute list |
| 📊 **Readings** | power, voltage, current, temperature, energy counters, flags, modes and versions |
| 🎛️ **Controls** | validated current limits, battery voltages, enum settings, charge/feed-in windows |
| 📅 **Station statistics** | daily, monthly, yearly and lifetime generation plus grid/consumption summaries |
| ⚡ **Energy Dashboard** | power and energy sensors are dashboard-ready |
| 🏠 **Multi-station** | one config entry per station |
| 🔒 **Token auth** | user + password with proactive refresh; token mode for setups that prefer it |

## Installation

**Settings → Marketplace → Add from link → `augustynski-lukasz/solar-of-things-ha` →
Install.** HACS and manual installation are equally supported.

Full steps, requirements and the upgrade/uninstall paths:
**[docs/installation.md](docs/installation.md)**.

## Configuration

Add the integration, choose **User ID + Password**, fill in your portal
credentials. Station and device ids are optional — the integration lists them.
Time zone defaults to `Asia/Manila`; set it to yours.

## Documentation

| Document | What it answers |
|---|---|
| [docs/installation.md](docs/installation.md) | install, configure, upgrade, uninstall |
| [docs/architecture.md](docs/architecture.md) | how discovery, polling and the entity policy work |
| [docs/entities.md](docs/entities.md) | which entities exist, what is disabled and why |
| [docs/settings.md](docs/settings.md) | controls, valid ranges, writing safely, 0 A and bypass |
| [docs/PROTOCOLS.md](docs/PROTOCOLS.md) | the vendor cloud API: auth, endpoints, payloads, quirks |
| [docs/automation-examples.md](docs/automation-examples.md) | dashboards, automations, EEPROM-friendly write patterns |
| [docs/troubleshooting.md](docs/troubleshooting.md) | `unknown`, `unavailable`, missing entities, orphan rows |
| [docs/development.md](docs/development.md) | layout, tests, deploying into HAOS, upstream policy |
| [docs/CREDITS.md](docs/CREDITS.md) | whose work this builds on |

## Support & scope

Built for the author's own hardware (a Sumry 3600 and an EASUN SMT-4KW-24V) and
shared publicly so others on the same platform can use and adapt it. Bug fixes
are best-effort and prioritised toward hardware that can actually be tested;
reports about other models are welcome, especially with exact field names and a
confirmed observation. There is no SLA and no roadmap commitment.

**Forking is a first-class option** — the licence is MIT precisely so a model
nobody here owns can be supported without waiting for anyone.

## Support my work

If this fork saved you an evening of reverse engineering, you can buy me a coffee:

<a href="https://buymeacoffee.com/augustynskh"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="41" width="174"></a>

<https://buymeacoffee.com/augustynskh>

## Contributing

1. Fork, branch, change.
2. `python3 -m py_compile custom_components/solar_of_things/*.py`
3. Run the tests: `python3 tests/run_tests.py tests/*.py`
4. Open a PR describing what was observed, on which model, and how it was
   verified.

Read [docs/development.md](docs/development.md) first — it explains the layers,
the clean-rebuild check and the rules for adding a control.

## Changelog

Full history in **[CHANGELOG.md](CHANGELOG.md)**.

## License

MIT — see [LICENSE](LICENSE).

---

<p align="center">
  A fork of <a href="https://github.com/Conexo-Casa/solar-of-things-ha">Solar of Things</a> by
  <a href="https://conexocasa.org">Conexo Casa</a> · maintained by
  <a href="https://github.com/augustynski-lukasz">@augustynski-lukasz</a><br>
  <a href="https://github.com/augustynski-lukasz/solar-of-things-ha/issues">Report a Bug</a> ·
  <a href="https://github.com/augustynski-lukasz/solar-of-things-ha/issues">Request a Feature</a>
</p>
