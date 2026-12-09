# PROTOCOLS — the vendor cloud API

Everything this integration knows about the Siseli API, in one place. None of
it is documented by the vendor; all of it was read from the portal's own traffic
and from the JavaScript bundle that signs the login request.

Values that identify a specific installation (account, station, device, dongle)
are written as `<...>` here on purpose.

## Hosts

| Host | Used for |
|---|---|
| `https://solar.siseli.com` | login, all data endpoints |
| `https://test.solar.siseli.com` | the same login path, used by the portal during testing |

Both are addressed as `API_AUTH_BASE_URL` / `API_BASE_URL` in `const.py`.

## Authentication

The portal uses a dual-token system: a signed login returns an access token and
a refresh token; data requests carry the access token in an `IOT-Token` header.

### Login

```
POST /apis/login/account
```

Signed with four headers derived from the request body:

```
IOT-Open-AppID     : <fixed app id>
IOT-Open-Nonce     : random 32-char hex
IOT-Open-Body-Hash : sha256(body_bytes).lower()
IOT-Open-Sign      : see below
```

Signing algorithm (`api/signing.py::_make_signed_headers`):

1. Build `{appId, bodyHash, nonce}`.
2. Sort keys alphabetically, join as `k1=v1&k2=v2` — no URL encoding.
3. base64-encode that string.
4. `HMAC-SHA256(b64_string, decrypted_app_secret)` — keep the raw bytes.
5. `IOT-Open-Sign` = `md5(hmac_bytes).hexdigest()`.

The app secret is not shipped in clear text. The bundle decrypts it with
AES-128-CBC where both the key and the IV come from `md5(appId)`
(`qe()` in `umi.js`):

```
key = md5(appId).lower()[:16]   (ASCII bytes)
iv  = md5(appId).lower()[16:]   (ASCII bytes)
plaintext = AES-128-CBC-ZeroPadding-decrypt(base64(encrypted_secret))
```

Response: `accessToken`, `refreshToken`, and their expiries.

### Refresh

```
POST /apis/login/refresh/access/token      {"refreshToken": "<token>"}
```

No `IOT-Token` header needed. The integration refreshes five minutes before
expiry (mirroring the portal's own behaviour) and raises `TokenExpiredError`
when the refresh token itself has expired, which is what triggers the HA reauth
flow.

### Authenticated requests

```
IOT-Token     : <accessToken>
IOT-Time-Zone : <IANA name, e.g. Europe/Warsaw>
```

`IOT-Time-Zone` matters: timestamps in responses are rendered in it, and the
wrong zone shifts every reading by hours.

## Endpoints

| Path | Method | Purpose |
|---|---|---|
| `/apis/login/account` | POST | login (signed) |
| `/apis/login/refresh/access/token` | POST | refresh the access token |
| `/apis/station/list` | POST | stations on the account |
| `/apis/device/list` | POST | devices under a station |
| `/apis/device/details` | GET | the portal's device card: serial, manufacturer, rated power, protocol |
| `/apis/device/query/attribute/group` | GET | **the attribute catalogue** |
| `/apis/deviceState/simple/state/latest/v1` | GET | live snapshot of every field |
| `/apis/deviceState/simple/attribute/keys/history/v1` | POST | time series |
| `/apis/deviceState/simple/energy/flow/v1` | GET | energy-flow card payload |
| `/apis/remote/device/configs/cache/get` | **POST** | current settings |
| `/apis/remote/device/config/write` | POST | write one setting |
| `/apis/stationOverView/stateAttributeSummary/category/{yearly,monthly,total}` | POST | station energy summaries |

### Station and device discovery

```json
POST /apis/station/list   {"page": 1, "count": 50}
POST /apis/device/list    {"page": 1, "count": 50, "stationId": "<id>"}
```

`stationId` is a numeric id of its own (18 digits here). It is **not** the
inverter serial, not the dongle DTU id and not the `deviceId`.

### Device identity

```
GET /apis/device/details?deviceId=<id>
```

The device list carries a name and little else. This call adds `serialNumber`
(`2703487934-1` — the dongle serial plus `-1`), `deviceManufacturerName`
(`Inverter Top One`), `ratedPower` (kW), `gatherProtocolNumber` and
`gatherProtocolVersionCode`, plus `isOnline` and `lastDataAt`. `model` is null
on this device, so the vendor's own name is the only model string available.

### The catalogue

```
GET /apis/device/query/attribute/group?deviceId=<id>
```

Returns `data.attributesGroups[]`, each with `groupName` and `attributes[]`.
A typical inverter exposes **269 attributes in 10 groups**, of which ~58 are
writable settings.

Per attribute:

| Field | Meaning |
|---|---|
| `key` | the protocol name (`acInputVoltage`, `maximumChargingCurrentSetting`) |
| `nameDisplay` | the label the app shows — use this verbatim |
| `unit` | measurement unit, empty for flags and modes |
| `valueType` | numeric / string / enum |
| `isStateAttribute` | it is a reading |
| `isConfigAttribute`, `isWritableConfigAttribute` | it is a setting / may be written |
| `enumValues` | `[{value, name}]`, the labels for an enum |
| `renderIn` | **bitmask of where the app displays it** |

`renderIn` bits, as observed in the app's own UI groups:

| Bit | Where |
|---|---|
| 1 | Details (the device page) |
| 2 | Analysis |
| 4 | Device Info |
| 8 | Near Collect |
| 16 | Energy-flow popup |
| 65536 | Device Settings |

`renderIn == 0` means the attribute is displayed **nowhere**: it exists in the
protocol, the device may even accept it, and the app never offers it. Those are
skipped. Adding `category=1&renderIn=1` to the query narrows the response to the
158 attributes rendered on the device page, and drops every setting — useful to
know before concluding "the API has no settings".

**The catalogue publishes no min/max/step.** Any range shown by a control comes
from a table validated against real hardware, never from the API.

### Live snapshot

```
GET /apis/deviceState/simple/state/latest/v1?deviceId=<id>&dataSource=1
```

~172 fields, each `{value, unit, valueDisplay, nameDisplay}` plus a `data.time`
stamp. This is the right source for "what does this unit report at all": the
capability probe compares it with the catalogue.

Two traps:

- `data.time` lags. Temperatures can move 3–4 °C/min while charging, so the same
  field read from the portal and from the device a minute apart can differ by
  ten degrees and both be right.
- A field can arrive here and still never be displayed: `transformerTemperature`
  is in the payload but absent from the catalogue, and reads a flat 1 °C.

Fields that are null upstream on the reference device: `batterySOC`,
`batteryPower`, `acOutputActivePower`, `gridPower`, `pvInputPower`. The
integration derives those itself.

### Time series

```json
POST /apis/deviceState/simple/attribute/keys/history/v1
{
  "deviceId": "<id>",
  "keys": ["batteryVoltage", "pvPower", "..."],
  "count": 50,
  "fromTime": "2026-12-09 12:00:00",
  "toTime":   "2026-12-09 13:00:00"
}
```

Response: `data.payload.timeSeries[]` — **one timestamp per column**, shared by
every field — plus `fields: {key: [values]}` aligned to it.

Consequences that shaped the integration:

- `timeSeries[-1]` is the next `fromTime`. Asking "everything since the last
  sample" is cheaper and more accurate than a fixed window.
- The device writes some fields only when they change (`pvPower`,
  `batteryCapacity`), so a window often carries **no row at all** for them. The
  integration keeps the previous value (sticky merge) and, if it has never seen
  one, fills from `state/latest`.
- Measured cadence on the reference device: **median 6.0 min, range 5.1–6.2**
  over three hours. A five-minute poll therefore re-reads the same sample most
  cycles; when the returned stamp is unchanged, skip the cycle.
- `count` only needs to cover the newest value. 2000 points per key is payload
  with no benefit.

Settings keys never appear in the time series (six checked, six absent). The
history of a setting is Home Assistant's recorder on the control entity.

### Energy flow

```
GET /apis/deviceState/simple/energy/flow/v1?deviceId=<id>&dataSource=1
```

The payload behind the app's energy-flow card: `pvPanelFlow`, grid, battery and
load cards, each `{key, value: {unit, value}}`. It carries a different
vocabulary from `state/latest` and includes fields the state stream omits, which
is why the integration reads it as a fallback and for the extra energy sensors.

### Settings

```
POST /apis/remote/device/configs/cache/get?deviceId=<id>       (POST — GET answers 405)
POST /apis/remote/device/config/write?deviceId=<id>
     {"deviceId": "<id>", "key": "<settingKey>", "value": <value>}
```

`cache/get` returns the current settings as a flat map of
`<settingKey>: value` — that is where every config key lives. `config/write`
takes the **config** key (`maximumMainsChargingCurrentSetting`), not the read
key (`maximumTotalChargingCurrent`); using the read key answers
`70134 Config attribute not exists`.

Success is `{"code": 0}`. The device applies the value at its next poll, so a
read-back immediately after a write can still show the old value.

Window settings take a string: `{"key": "acChargingTime", "value": "00:00~01:00"}`.
`00:00~00:00` disables the window. The firmware rounds to whole hours: `07:30`
is stored and read back as `07:00`.

### Station summaries

```json
POST /apis/stationOverView/stateAttributeSummary/category/yearly?stationId=<id>
{"time": "2026"}
POST .../category/monthly?stationId=<id>   {"time": "2026-12"}
POST .../category/total?stationId=<id>
```

Response items look like
`{"property": {"key": "pvGeneratedEnergy", "unit": "kWh"}, "timePoints": [{"time": "2026-10", "value": 49.839}]}`.

## Two vocabularies, and the aliases between them

The state stream and the settings cache name the same thing differently:

| Meaning | state key | settings key |
|---|---|---|
| max total charging current | `maximumTotalChargingCurrent` | `maximumChargingCurrentSetting` |
| max mains charging current | `maxUtilityChargeCurrent` | `maximumMainsChargingCurrentSetting` |
| battery SOC | `batterySOC` (null here) | — |
| battery capacity % | `batteryCapacity` | — |

Equal numbers are coincident defaults, not proof of identity. The integration
keeps both, one as a sensor and one as a number, and never aliases them.

`batteryCapacity` and `batterySOC` are **different fields that can disagree** —
95 % vs 100 % in the same window on this device. Do not assume one is a typo of
the other.

## Error codes seen

| Code / status | Meaning |
|---|---|
| `70101 DtuID not exists` | wrong dongle id in a `IOT-DTUID` header (not used by this integration) |
| `70104 DtuID is missing` | that header is required but absent |
| `70134 Config attribute not exists` | config key misspelled, or a read key used where a config key is required |
| `71104` | malformed passthrough request (no `CR`) |
| HTTP 405 | `configs/cache/get` called with GET |
| HTTP 401 | access token expired — refresh, then reauth if the refresh token is dead |
| `code: 0` on a **generator** call | the frame was *built*, not validated, and nothing reached the device |

## Endpoints that look promising and are not

Probed on this device, recorded so nobody re-derives the same negative:

| Endpoint | Result |
|---|---|
| `POST /apis/deviceOffset/totally` `{"deviceId"}` | `data: []` — no totals for this device. The Python SDK's `get_device_energy_totals()` is built on it and returns nothing here too. |
| `POST /apis/deviceOverView/stateAttributeSummary/category/{daily,monthly,total,yearly}` | HTTP 400 without a `summaryCategoryKey`, and no endpoint exposes the list of valid keys. Unusable without more reverse engineering. |
| `POST /apis/deviceOverView/generatedEnergy/daily` | works, but **PV only**: 48 half-hour buckets with `generatedEnergy`, nothing about battery or grid flows. |
| `GET /apis/remote/device/state/report/fast/supported` | `false` — fast reporting is not available for this dongle. |
| `GET /apis/deviceState/simple/gatherAttributes/v1?category=1&renderIn=1` | 158 flat attributes (`key`, `name`, `unit`, `valueType`) — a lighter display list, but without `isWritable`, `enumValues` or `renderIn`, so the grouped catalogue stays the better source. |

**There is no server-side battery or grid energy total.** Charge, discharge,
import and export only exist as instantaneous power, which is why the
integration integrates them itself. Anything that promises to replace those
integrators has to be checked against this table first.

**The snapshot is not live.** Four `state/latest` calls five seconds apart
returned the identical `data.time` and identical values: the cloud holds one
snapshot until the dongle uploads again (~5–6 min). Polling faster than that
costs requests and buys no freshness; `fast/supported` is `false` here anyway.

## Transport policy

How the client treats failures, and why:

| Situation | Behaviour |
|---|---|
| connection error, timeout, 502/503/504 | retried twice with exponential backoff (0.5 s, 1 s) |
| HTTP 429 | retried, but `Retry-After` wins (capped at 30 s); then `RateLimitError` |
| HTTP 401/403 | one forced token refresh, then a single replay; still failing means `ConfigEntryAuthFailed`, so Home Assistant raises its own reauth prompt |
| any other 4xx/5xx | `NetworkError` with the status, no retry |
| body is not JSON, or not `{code, message, data}` | `InvalidResponseError` |
| `code != 0` in the body | `ApiError` carrying the code and message |
| `POST /apis/remote/device/config/write` | **never** retried — the endpoint has no idempotency key, so a second send could apply the same setting twice |

The write path is refused a retry by URL even when a caller asks for one, which
is the same defence the Python SDK uses. Reads are idempotent and cheap
(~0.4 s), so retrying them is free.



- No min/max/step for settings (see above).
- No error text worth showing a user; the codes above are all you get.
- No push. Everything is polling, and the portal's own polling schedule decides
  how fresh a reading is.

For the fields this integration publishes, see [entities.md](entities.md); for
how it uses them, [architecture.md](architecture.md).
