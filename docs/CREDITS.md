# Credits

This fork stands on other people's work. Everything below shaped the code; every claim in
this repository was re-checked against real hardware, but the starting points were theirs.

## Upstream

- **Conexo-Casa** — [solar-of-things-ha](https://github.com/Conexo-Casa/solar-of-things-ha),
  the integration this fork is based on (MIT). The portal client, the config flow and the
  entity model started there.
- Anyone who reported and diagnosed issues upstream — the alias handling for HPVINV02,
  the per-string PV split and the summary parsing all began as bug reports with captures.

## Reference clients and protocol notes

- **Hyllesen** — [solar-of-things-solar-usage](https://github.com/Hyllesen/solar-of-things-solar-usage),
  a Node.js client that documents the portal's request shapes.
- **vvkor** — [python-siseli](https://github.com/vvkor/python-siseli) (MIT) and
  [ha-siseli](https://github.com/vvkor/ha-siseli). We do not depend on the SDK, but its
  error taxonomy, retry/backoff rules and "never retry a write" guard were the model for
  `api/client.py`, and it was used to cross-check the endpoint set.
- **redhunt07** — [ha-solar-of-things-cloud](https://github.com/redhunt07/ha-solar-of-things-cloud)
  and **yuraantonov11** — [ha-smart-inverter](https://github.com/yuraantonov11/ha-smart-inverter):
  independent attempts at the same portal, useful for confirming field names.
- **ljulina** and the other authors who documented the `HEEP*` blocks for these inverters,
  which is what the sibling BLE project is built on.

## Home Assistant

- The Home Assistant project and the `hassfest` / HACS validation actions, which caught
  several packaging mistakes before users did.

If your work is used here and not credited the way you would like, open an issue and it will
be fixed.
