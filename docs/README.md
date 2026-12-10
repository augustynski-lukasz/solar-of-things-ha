# Documentation

Start with the question you have, not with the file tree.

| If you want to… | Read |
|---|---|
| install, configure or upgrade | [installation.md](installation.md) |
| understand how entities are decided | [architecture.md](architecture.md) |
| know which entities exist and why some are disabled | [entities.md](entities.md) |
| change a setting safely, or build a tariff/charge automation | [settings.md](settings.md) |
| call the vendor API yourself, or debug a response | [PROTOCOLS.md](PROTOCOLS.md) |
| copy a working dashboard or automation | [automation-examples.md](automation-examples.md) |
| fix an `unknown`/`unavailable` entity or a missing reading | [troubleshooting.md](troubleshooting.md) |
| work on the code | [development.md](development.md) |
| see whose work this builds on | [CREDITS.md](CREDITS.md) |

## The one rule that explains most of the code

The vendor's **attribute catalogue** decides which entities exist; the
**device's own state payload** decides which of them this unit actually reports;
a **validated range table** decides which settings may be written.

Anything that breaks one of those three — a hardcoded sensor list, a control
without a range, an entity for a field the unit never sends — is a bug, even
when it happens to work on one model.

## Conventions in these documents

- `<device>` stands for the integration's device slug, e.g.
  `easun_smt_4kw_24v_wifi`.
- Numbers quoted (entity counts, sampling cadence, current limits) were measured
  on the reference installation and are stated as measurements, not guarantees.
- API details live in `PROTOCOLS.md` only; other documents link there instead of
  repeating them.
