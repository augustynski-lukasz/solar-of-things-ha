# ☀️ Solar of Things — Home Assistant Integration

<p align="center">
  <a href="https://github.com/Conexo-Casa/solar-of-things-ha/releases/latest">
    <img src="https://img.shields.io/github/v/release/Conexo-Casa/solar-of-things-ha?style=for-the-badge&label=Latest%20Release&color=orange" alt="Latest Release">
  </a>
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=Conexo-Casa&repository=solar-of-things-ha&category=integration">
    <img src="https://img.shields.io/badge/HA%20Marketplace-custom%20repository-41BDF5.svg?style=for-the-badge" alt="Home Assistant Marketplace">
  </a>
  <a href="https://www.home-assistant.io/">
    <img src="https://img.shields.io/badge/Home%20Assistant-2023.6%2B-41BDF5?style=for-the-badge&logo=home-assistant" alt="Home Assistant">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/github/license/Conexo-Casa/solar-of-things-ha?style=for-the-badge" alt="MIT License">
  </a>
</p>

<p align="center">
  <strong>Monitor and control your Siseli-connected solar inverter from Home Assistant.</strong><br>
  Readings, settings and energy statistics — from the same API the vendor portal uses.
</p>

---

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

**Settings → Marketplace → Add from link → `Conexo-Casa/solar-of-things-ha` →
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

## Support & scope

Built for the author's own hardware (a Sumry 3600 and an EASUN SMT-4KW-24V) and
shared publicly so others on the same platform can use and adapt it. Bug fixes
are best-effort and prioritised toward hardware that can actually be tested;
reports about other models are welcome, especially with exact field names and a
confirmed observation. There is no SLA and no roadmap commitment.

**Forking is a first-class option** — the licence is MIT precisely so a model
nobody here owns can be supported without waiting for anyone.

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
  Built by <a href="https://conexocasa.org">Conexo Casa</a> — accessible technology for everyone<br>
  <a href="https://github.com/Conexo-Casa/solar-of-things-ha/issues">Report a Bug</a> ·
  <a href="https://github.com/Conexo-Casa/solar-of-things-ha/issues">Request a Feature</a>
</p>
