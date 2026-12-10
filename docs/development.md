# Development

Layout, tests, deploy, and the rules that keep this fork maintainable.

## Layout

```
custom_components/solar_of_things/
├── api/               the vendor API — no Home Assistant imports anywhere
│   ├── client.py      transport: session, retry policy, token lifetime, endpoints
│   ├── signing.py     IOT-Open-* request signing and app-secret decryption
│   ├── parsing.py     payload → numbers (time series, energy flow, summaries)
│   ├── catalogue.py   catalogue → EntitySpec (classify, build_specs)
│   ├── const.py       endpoints, credentials, reading tables, catalogue policy
│   └── errors.py      the exception tree
├── __init__.py        setup, coordinators, catalogue cache (compacted on disk)
├── const.py           Home Assistant-side config: DOMAIN, CONF_*, intervals
├── config_flow.py     UI flow (credentials, station/device picker, options)
├── device.py          device registry helpers
├── sensor.py          reading entities
├── number.py select.py switch.py text.py    control entities
├── util.py            config-field helpers (whitespace, time zones)
└── translations/      UI strings (en)
```

The split that matters: **everything under `api/` is free of Home Assistant
imports and free of I/O outside `client.py`**, so the wire protocol, the payload
parsers and the entire entity policy are testable against captured payloads
without a running instance.

Add to `api/` when the code would still make sense talking to the vendor's API
from a plain script. Add to the package root when it needs `hass`, an entity
platform or a config entry. The dependency points one way: root → `api/`,
never back.

Every platform consumes the same `EntitySpec`. There is no per-platform
definition table and no second shape a sensor can arrive in: a spec either comes
from the catalogue, from `derived_specs()` or from `station_specs()`, and the
platform turns it into an entity.

## Tests

```bash
python3 -m py_compile custom_components/solar_of_things/*.py
python3 tests/run_tests.py tests/test_*.py
```

`tests/run_tests.py` is a small pytest stand-in (parametrize, fixtures,
`approx`, `raises`, `caplog`) so the pure-logic tests run on a host without
pytest.  Tests that need Home Assistant's own harness — the config flow and
the device registry — skip themselves through `pytest.importorskip` and only
run in CI.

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

Everything in `api/` can be exercised against captured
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
