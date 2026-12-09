# Development

Layout, tests, deploy, and the rules that keep this fork maintainable.

## Layout

```
custom_components/solar_of_things/
├── __init__.py        setup, coordinator, catalogue cache (compacted on disk)
├── api.py             the vendor API client — endpoints, signing, parsing
├── attributes.py      catalogue → EntitySpec (pure functions, no HA imports)
├── const.py           endpoint paths, derived readings, catalogue policy tables
├── config_flow.py     UI flow (credentials, station/device picker, options)
├── device.py          device registry helpers
├── sensor.py          reading entities
├── number.py select.py switch.py text.py    control entities
├── util.py            value coercion, unit helpers
└── translations/      UI strings (en)
```

The split that matters: **`attributes.py` has no Home Assistant imports and no
I/O**, so the entire entity policy is testable against a captured catalogue
payload without a running instance.

Every platform consumes the same `EntitySpec`. There is no per-platform
definition table and no second shape a sensor can arrive in: a spec either comes
from the catalogue, from `derived_specs()` or from `station_specs()`, and the
platform turns it into an entity.

## Tests

```bash
python3 -m py_compile custom_components/solar_of_things/*.py
python3 tests/run_tests.py tests/test_attributes.py tests/test_time_series_window.py
```

35 tests cover: catalogue parsing, the classification matrix (readings, enum
labels, unit-less values, controls, forbidden settings, disabled groups),
voltage-family scaling, the capability probe, the display-mask rules, sticky
merge and the time-series window.

The tests are plain functions with a tiny `parametrize`/`raises` shim, so they
run without pytest — useful on a host that has none.

## Deploying into Home Assistant OS

```bash
tar czf /tmp/deploy.tgz -C <build> solar_of_things
# copy into the VM, then:
rm -rf /config/custom_components/solar_of_things
tar xzf /tmp/deploy.tgz -C /config/custom_components
chown -R 1000:1000 /config/custom_components/solar_of_things
```

**Only a restart re-imports module code.** `homeassistant.reload_config_entry`
and `homeassistant.reload_all` return 200 and keep the cached module, so a
deployed file plus a reload silently keeps running the old version. Copy the
files **before** the restart; a restart that lands while the old files are in
place loads the old code and the new entities are simply absent.

## Iterating without the device

Everything in `attributes.py` and the parsers can be exercised against captured
payloads. When a rule changes:

1. add a test that fails for the old behaviour, not just passes for the new one,
2. keep a captured catalogue in the test fixtures — a hand-written payload
   encodes the assumption it is supposed to test,
3. run the suite before deploying.

Rules that need the device (does this model report `pv2Voltage`) are proven by
the capability probe at runtime, and the evidence is the entity list after a
clean rebuild.

## The clean-rebuild check

The only proof that *creation* works — and not a leftover registry — is a wipe:

1. stop core,
2. delete every entity and device of the entry,
3. start core,
4. expect `unavailable: 0`, `unknown: 0` and the documented platform counts.

Anything that only appears because it survived from before will be missing
here, which is the point.

## Adding a control

1. capture the device's current value from the settings cache,
2. establish a safe range (hardware notes, datasheet, or a deliberate test on a
   spare), and write it into `CATALOGUE_LIMITS` (or the battery-voltage table),
3. add a test in `test_attributes.py`,
4. deploy, rebuild, confirm the entity appears with the expected bounds.

A control without a validated range is a defect, not a feature request.

## Upstream policy

This fork carries three groups of change: protocol fixes, catalogue-driven
discovery, and control features. When proposing anything upstream:

- keep the diff to the topic — no refactors of untouched files,
- never include credentials, device ids, station ids or dongle ids,
- describe behaviour, not just code: what was observed, on which model, and how
  it was verified.

For the vendor API itself, see [PROTOCOLS.md](PROTOCOLS.md).
