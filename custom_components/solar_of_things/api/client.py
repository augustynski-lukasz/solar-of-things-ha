"""API client for Solar of Things (solar.siseli.com).

Authentication strategy
─────────────────────────────────────────────────────────────────────────────
The portal uses a dual-token system.  Login is signed with the IOT Open
Platform scheme; the algorithm and the app-secret decryption live in
`signing.py`, and the payload rules in `parsing.py` — this module owns the
transport: sessions, the retry policy, token lifetime and the endpoints.

After successful login the server returns an accessToken (used as
IOT-Token header for data requests) and a refreshToken.

This class supports three auth modes, tried in priority order:

  1. User-ID + password  (recommended)
     • Call login() at startup → stores both tokens in memory.
     • _ensure_token_valid() checks expiry before every API call and
       proactively refreshes (TOKEN_REFRESH_LEAD_SECONDS = 5 min before
       expiry, mirroring the portal JS behaviour).
     • If refresh fails, raises TokenExpiredError so the HA integration
       can trigger a re-auth flow.

  2. Token-pair (accessToken + refreshToken) without password
     • User pastes both tokens from DevTools.
     • Same proactive-refresh logic; re-auth needed when refreshToken
       expires.

  3. Legacy IOT-token only (backwards compatibility)
     • No refresh possible; raises TokenExpiredError on 401 so HA can
       prompt the user to re-enter a fresh token.

Usage in Home Assistant
─────────────────────────────────────────────────────────────────────────────
  api = SolarOfThingsAPI(
      user_id="myaccount",
      password="secret",          # or omit and pass iot_token=
      time_zone="Asia/Manila",
      on_token_refreshed=_save_tokens_callback,
  )
  await hass.async_add_executor_job(api.login)
  data = await hass.async_add_executor_job(api.fetch_latest_data, device_id)
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Callable

import requests

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

from .parsing import (
    _AC_OUTPUT_UNIT_KEYS,
    _POWER_UNIT_SCALE,
    _coerce_number,
    _describe_summary_properties,
    _flatten_flow_cards,
    _parse_expiry,
    _parse_sample_time,
    has_realtime_values,
    map_energy_flow_fields,
    missing_realtime_keys,
    parse_monthly_summary,
    split_pv_strings,
    sum_real_points,
)
from .signing import _make_signed_headers
from .errors import (
    ApiError,
    AuthenticationError,
    EnergyFlowRuleNotConfiguredError,
    InvalidResponseError,
    NetworkError,
    RateLimitError,
    TokenExpiredError,
)
from .const import (
    API_BASE_URL,
    API_AUTH_BASE_URL,
    API_LOGIN,
    API_REFRESH_TOKEN as API_REFRESH_TOKEN_ENDPOINT,
    API_TIME_SERIES,
    API_MONTHLY_SUMMARY,
    API_SUMMARY_MONTHLY,
    API_SUMMARY_TOTAL,
    SUMMARY_CATEGORY,
    API_STATE_LATEST, API_ATTRIBUTE_GROUPS,
    API_DEVICE_DETAILS,
    API_DEVICE_LIST,
    API_STATION_LIST,
    API_SETTINGS_GET,
    API_SETTINGS_SET,
    API_ENERGY_FLOW,
    ENERGY_FLOW_RULES,
    DERIVED_READINGS,
    SETTING_KEY_ALIASES,
    IOT_APP_ID,
    IOT_APP_SECRET_ENC,
    TOKEN_REFRESH_LEAD_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

_DEFAULT_TZ = "Asia/Manila"


# ──────────────────────────────────────────────────────────────────────────────
# Custom exceptions
# ──────────────────────────────────────────────────────────────────────────────

_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})
_MAX_RETRIES = 2
_RETRY_BACKOFF = 0.5

#: Paths that must never be re-sent after an ambiguous failure: the write has
#: no idempotency key, so a retry could apply the same setting twice.
_NON_RETRYABLE_PATHS = ("/apis/remote/device/config/write",)


def _mask_account(account: str | None) -> str:
    """Enough of the login to recognise it in a log, not enough to leak it."""
    if not account:
        return "?"
    return account[0] + "***" if len(account) > 1 else "***"


def _retry_after(response: requests.Response) -> float | None:
    try:
        return max(0.0, float(response.headers.get("Retry-After", "")))
    except (TypeError, ValueError):
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Signing helpers  (reverse-engineered from portal umi.js)
# ──────────────────────────────────────────────────────────────────────────────







# ──────────────────────────────────────────────────────────────────────────────
# Helper: parse Siseli ISO expiry strings safely
# ──────────────────────────────────────────────────────────────────────────────





# ──────────────────────────────────────────────────────────────────────────────
# Energy-flow fallback mapping
# ──────────────────────────────────────────────────────────────────────────────





# Station-summary property keys holding monthly load consumption.  Listed in
# the owner's station summary (kWh); published only when the portal flags the
# month as a real value, so stations that don't record it read unknown.
MONTHLY_CONSUMPTION_KEYS: tuple[str, ...] = ("consumeElectricityQuantity",)












def resolve_setting_key(settings: Any, canonical: str) -> str | None:
    """Return whichever alias of `canonical` is actually present in `settings`.

    `settings` is the raw {settingKey: settingObject} dict from
    get_device_settings(). Pure function: no network access, no instance
    state, so read (current value) and write (which key to send) always agree
    on the exact same resolution.

    Returns None when the device's writable-config listing doesn't expose any
    known alias of this setting at all (issue #18: a FCHAO inverter doesn't
    expose batteryChargeLimit / batteryDischargeLimit / gridChargeLimit under
    ANY known name) — callers use this to report the entity unavailable
    rather than send a write that is guaranteed to fail with
    code=70134 "Config attribute not exists".
    """
    if not isinstance(settings, dict):
        return None
    for candidate in SETTING_KEY_ALIASES.get(canonical, (canonical,)):
        if candidate in settings:
            return candidate
    return None






# ──────────────────────────────────────────────────────────────────────────────
# Main API client
# ──────────────────────────────────────────────────────────────────────────────

class SolarOfThingsAPI:
    """Solar of Things API wrapper with automatic token refresh.

    Parameters
    ----------
    user_id:            Siseli portal login account / user-ID (preferred auth method).
    password:           Siseli portal password.
    iot_token:          Legacy/manual IOT-Token (used when user_id/password absent).
    refresh_token:      Stored refresh token (persisted between HA restarts).
    access_token_expires: ISO-8601 string of current access-token expiry.
    refresh_token_expires: ISO-8601 string of current refresh-token expiry.
    time_zone:          IOT-Time-Zone header value.
    on_token_refreshed: Optional callback(access_token, refresh_token,
                        access_expires_iso, refresh_expires_iso) called after
                        every successful token refresh so the HA entry can
                        persist the new tokens without restarting.
    """

    def __init__(
        self,
        *,
        user_id: str | None = None,
        password: str | None = None,
        iot_token: str | None = None,
        refresh_token: str | None = None,
        access_token_expires: str | None = None,
        refresh_token_expires: str | None = None,
        time_zone: str | None = None,
        on_token_refreshed: Callable[[str, str, str, str], None] | None = None,
    ) -> None:
        self._user_id = user_id
        self._password = password
        self._time_zone = time_zone or _DEFAULT_TZ
        self._on_token_refreshed = on_token_refreshed
        #: Newest sample timestamp seen per device, taken from the response
        #: itself (``payload.timeSeries[-1]``).  The coordinator uses it both
        #: as the next ``fromTime`` and to detect that nothing new arrived.
        self._sample_times: dict[str, str] = {}

        # Token state
        self._access_token: str = iot_token or ""
        self._refresh_token: str = refresh_token or ""
        self._access_expires: datetime | None = _parse_expiry(access_token_expires)
        self._refresh_expires: datetime | None = _parse_expiry(refresh_token_expires)

        # Thread-safety for concurrent refresh calls
        self._refresh_lock = threading.Lock()

        # Per-device W-per-unit factor for the time-series acOutputActivePower,
        # learned once from the energy-flow payload's own unit tag (#42).
        self._ac_output_scale: dict[str, float] = {}
        # Devices whose portal has no energy-flow rule (code 70132): skip the
        # per-poll energy-flow fetch for them instead of failing every 5 minutes.
        self._no_energy_flow: set[str] = set()
        # Devices whose energy-flow payload carried none of the extra fields
        # (#41) — checked once, then never re-fetched.
        # Fields from the most recent energy-flow fetch per device, so one
        # poll never fetches it twice.
        self._flow_cache: dict[str, dict[str, Any]] = {}

        # Determine auth mode
        if user_id and password:
            self._auth_mode = "password"
        elif iot_token and refresh_token:
            self._auth_mode = "token_pair"
        elif iot_token:
            self._auth_mode = "legacy"
        else:
            raise ValueError("Provide either (user_id + password) or iot_token.")

        # HTTP session (headers updated after every token refresh)
        self.session = requests.Session()
        self._apply_token_headers()

    # ─── Session headers ───────────────────────────────────────────────────────

    def _apply_token_headers(self) -> None:
        """Write the current access token into the session headers."""
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
                "IOT-Token": self._access_token,
                "IOT-Time-Zone": self._time_zone,
                "Origin": "https://solar.siseli.com",
                "Referer": "https://solar.siseli.com/",
                # Keep this version in sync with manifest.json on each release.
                "User-Agent": (
                    "HomeAssistant-SolarOfThings/2.5.0 "
                    "(+https://github.com/Conexo-Casa/solar-of-things-ha)"
                ),
            }
        )

    # ─── Public auth helpers ───────────────────────────────────────────────────

    def login(self) -> None:
        """Authenticate with user-ID + password and store the resulting tokens.

        Uses the IOT Open Platform signed request format discovered from the
        portal JS bundle.  The login endpoint is:
          POST https://solar.siseli.com/apis/login/account

        The password is sent as MD5(plaintext_password) lowercase hex — this
        is how the portal processes it before transmitting.

        Raises AuthenticationError on bad credentials, or requests.RequestException
        on network failure.  Safe to call from a background thread.
        """
        if self._auth_mode not in ("password",):
            raise RuntimeError("login() requires user_id + password auth mode.")

        _LOGGER.debug("SolarOfThings: logging in as %s", _mask_account(self._user_id))

        import json as _json
        # The Siseli portal transmits the password as MD5(plaintext) lowercase hex —
        # the server rejects plaintext with error code 7.  This is a protocol
        # requirement of the upstream API, not a choice we can change.  The hash
        # is sent over HTTPS, so the transport layer provides confidentiality.
        # CodeQL alert suppressed: MD5 use here is non-cryptographic (protocol-mandated
        # pre-hashing by the upstream service), not used for storage or key derivation.
        password_md5 = hashlib.md5(self._password.encode("utf-8")).hexdigest()  # noqa: S324
        payload = {
            "account": self._user_id,
            "password": password_md5,
        }
        body_bytes = _json.dumps(payload, separators=(",", ":")).encode("utf-8")

        headers = _make_signed_headers(body_bytes)

        resp = self._request(
            "POST",
            f"{API_AUTH_BASE_URL}{API_LOGIN}",
            data=body_bytes,
            headers=headers,
            auth=False,
        )
        data = self._parse(resp, allow_error_codes=True)

        if data.get("code") not in (0, None, "0"):
            msg = data.get("message") or data.get("msg") or str(data)
            raise AuthenticationError(f"Login failed: {msg}")

        self._store_tokens(data.get("data") or data)

    def refresh_access_token(self) -> None:
        """Use the stored refresh token to obtain a new access token.

        Raises TokenExpiredError if the refresh token is also expired or invalid.
        """
        if not self._refresh_token:
            raise TokenExpiredError("No refresh token available.")

        _LOGGER.debug("SolarOfThings: refreshing access token")

        try:
            resp = self._request(
                "POST",
                f"{API_AUTH_BASE_URL}{API_REFRESH_TOKEN_ENDPOINT}",
                json_body={"refreshToken": self._refresh_token},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json; charset=utf-8",
                    "Origin": "https://solar.siseli.com",
                    "Referer": "https://solar.siseli.com/",
                },
                auth=False,
            )
        except NetworkError as err:
            if err.http_status in (401, 403):
                raise TokenExpiredError(
                    "Refresh token rejected by server (expired or invalid)."
                ) from err
            raise

        data = self._parse(resp, allow_error_codes=True)

        if data.get("code") not in (0, None, "0"):
            raise TokenExpiredError(
                f"Refresh failed: code={data.get('code')} message={data.get('message')}"
            )

        self._store_tokens(data.get("data") or data)

    # ─── Internal token management ─────────────────────────────────────────────

    def _store_tokens(self, payload: dict[str, Any]) -> None:
        """Extract tokens from a login/refresh response payload and persist them."""
        access = (
            payload.get("accessToken")
            or payload.get("iotToken")
            or payload.get("token")
            or ""
        )
        refresh = payload.get("refreshToken") or ""
        access_exp = (
            payload.get("accessTokenWillExpiredAt")
            or payload.get("accessTokenExpiredAt")
            or ""
        )
        refresh_exp = (
            payload.get("refreshTokenWillExpiredAt")
            or payload.get("refreshTokenExpiredAt")
            or ""
        )

        if not access:
            raise AuthenticationError(
                f"Login/refresh response did not contain an access token. "
                f"Keys received: {list(payload.keys())}"
            )

        self._access_token = access
        self._refresh_token = refresh
        self._access_expires = _parse_expiry(access_exp)
        self._refresh_expires = _parse_expiry(refresh_exp)

        # Update session header immediately
        self._apply_token_headers()

        _LOGGER.debug(
            "SolarOfThings: token updated, expires=%s",
            self._access_expires.isoformat() if self._access_expires else "unknown",
        )

        # Notify the HA integration so it can persist the new token state
        if self._on_token_refreshed:
            try:
                self._on_token_refreshed(
                    self._access_token,
                    self._refresh_token,
                    self._access_expires.isoformat() if self._access_expires else "",
                    self._refresh_expires.isoformat() if self._refresh_expires else "",
                )
            except Exception as cb_err:  # pragma: no cover
                _LOGGER.warning("Token-refresh callback raised: %s", cb_err)

    def _token_needs_refresh(self) -> bool:
        """Return True if the access token is absent or about to expire."""
        if not self._access_token:
            return True
        if self._access_expires is None:
            # Unknown expiry: only refresh if we already have a refresh token
            return bool(self._refresh_token)
        lead = timedelta(seconds=TOKEN_REFRESH_LEAD_SECONDS)
        return datetime.now(timezone.utc) >= (self._access_expires - lead)

    def _ensure_token_valid(self) -> None:
        """Proactively refresh the access token if needed.

        Thread-safe: uses a lock so parallel coordinator updates don't
        trigger multiple simultaneous refresh calls.

        Raises TokenExpiredError when all refresh strategies are exhausted.
        """
        if not self._token_needs_refresh():
            return

        with self._refresh_lock:
            # Double-check inside the lock (another thread may have refreshed)
            if not self._token_needs_refresh():
                return

            _LOGGER.info("SolarOfThings: access token expiring; attempting refresh")

            # Strategy 1: use refresh token
            if self._refresh_token:
                try:
                    self.refresh_access_token()
                    return
                except TokenExpiredError:
                    _LOGGER.warning(
                        "SolarOfThings: refresh token expired/invalid; "
                        "attempting re-login"
                    )
                except Exception as err:
                    _LOGGER.error("SolarOfThings: token refresh request failed: %s", err)

            # Strategy 2: re-login with stored credentials
            if self._auth_mode == "password" and self._user_id and self._password:
                try:
                    self.login()
                    return
                except AuthenticationError as err:
                    raise TokenExpiredError(
                        f"Re-login failed (credentials rejected): {err}"
                    ) from err
                except Exception as err:
                    raise TokenExpiredError(
                        f"Re-login failed (network error): {err}"
                    ) from err

            # Strategy 3: nothing left — tell HA to trigger re-auth
            raise TokenExpiredError(
                "Access token expired and no refresh strategy succeeded. "
                "Please re-authenticate in Home Assistant."
            )

    # ─── Internal HTTP helper ──────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 30,
        retry: bool = True,
        auth: bool = True,
    ) -> requests.Response:
        """Send one request, retrying only what is safe to repeat.

        Transient failures (connection, timeout, 429, 502-504) are retried with
        exponential backoff; ``Retry-After`` wins when the server sends it.  A
        401/403 triggers one forced token refresh and a single replay.  Writes
        pass ``retry=False`` — the write endpoint has no idempotency key, so a
        second send could apply the same setting twice.
        """
        retryable = retry and not any(url.endswith(path) for path in _NON_RETRYABLE_PATHS)
        attempts = 1 + (_MAX_RETRIES if retryable else 0)
        reauthenticated = False
        attempt = 0

        while True:
            if auth:
                self._ensure_token_valid()
            request_headers = dict(headers or {})
            if auth:
                request_headers.setdefault("IOT-Token", self._access_token or "")
                request_headers.setdefault("IOT-Time-Zone", self._time_zone)

            try:
                response = self.session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    data=data,
                    headers=request_headers,
                    timeout=timeout,
                )
            except requests.RequestException as err:
                attempt += 1
                if attempt < attempts:
                    _LOGGER.debug(
                        "SolarOfThings: retrying %s %s after %s", method, url.split("?")[0], err
                    )
                    time.sleep(_RETRY_BACKOFF * (2 ** (attempt - 1)))
                    continue
                raise NetworkError(f"{method} {url.split('?')[0]} failed: {err}") from err

            status = response.status_code

            if status in (401, 403) and auth and not reauthenticated:
                reauthenticated = True
                _LOGGER.warning(
                    "SolarOfThings: received %s; forcing token refresh", status
                )
                self._access_expires = None
                self._ensure_token_valid()
                continue

            if status in _RETRYABLE_STATUSES:
                attempt += 1
                if attempt < attempts:
                    wait = _retry_after(response) if status == 429 else None
                    time.sleep(
                        min(wait, 30.0)
                        if wait is not None
                        else _RETRY_BACKOFF * (2 ** (attempt - 1))
                    )
                    continue
                if status == 429:
                    raise RateLimitError(
                        f"HTTP 429 for {method} {url.split('?')[0]}",
                        retry_after=_retry_after(response),
                    )
                raise NetworkError(
                    f"HTTP {status} for {method} {url.split('?')[0]}", http_status=status
                )

            if not response.ok:
                raise NetworkError(
                    f"HTTP {status} for {method} {url.split('?')[0]}", http_status=status
                )
            return response

    @staticmethod
    def _parse(response: requests.Response, *, allow_error_codes: bool = False) -> dict[str, Any]:
        """Return the JSON body, or fail with something better than a traceback.

        The API always answers ``{code, message, data}``; anything else is a
        proxy error page or a changed contract, and should say so.
        """
        try:
            body = response.json()
        except ValueError as err:
            raise InvalidResponseError(
                f"Response from {response.url.split('?')[0]} is not JSON"
            ) from err
        if not isinstance(body, dict):
            raise InvalidResponseError(
                f"Response from {response.url.split('?')[0]} has unexpected shape"
            )
        code = body.get("code")
        if not allow_error_codes and code not in (0, None, "0"):
            raise ApiError(code, str(body.get("message") or body.get("msg") or ""))
        return body

    def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: int = 30,
        allow_error_codes: bool = False,
    ) -> dict[str, Any]:
        """POST to a data endpoint and return the parsed body."""
        response = self._request(
            "POST", f"{API_BASE_URL}{path}", json_body=payload, timeout=timeout
        )
        return self._parse(response, allow_error_codes=allow_error_codes)

    def _get(
        self,
        path: str,
        params: dict[str, Any],
        *,
        timeout: int = 30,
        allow_error_codes: bool = False,
    ) -> dict[str, Any]:
        """GET from a data endpoint and return the parsed body."""
        response = self._request(
            "GET", f"{API_BASE_URL}{path}", params=params, timeout=timeout
        )
        return self._parse(response, allow_error_codes=allow_error_codes)

    # ─── Public properties (for persistence in HA config entry) ───────────────

    @property
    def access_token(self) -> str:
        return self._access_token

    @property
    def refresh_token(self) -> str:
        return self._refresh_token

    @property
    def access_token_expires_iso(self) -> str:
        return self._access_expires.isoformat() if self._access_expires else ""

    @property
    def refresh_token_expires_iso(self) -> str:
        return self._refresh_expires.isoformat() if self._refresh_expires else ""

    # ─── Time helpers ──────────────────────────────────────────────────────────

    def _now(self) -> datetime:
        if ZoneInfo:
            try:
                return datetime.now(tz=ZoneInfo(self._time_zone))
            except Exception:
                return datetime.now()
        return datetime.now()

    def _format_time(self, dt: datetime) -> str:
        if ZoneInfo:
            try:
                dt = dt.astimezone(ZoneInfo(self._time_zone))
            except Exception:
                pass
        return dt.replace(microsecond=0).isoformat()

    # ─── Station → device listing ──────────────────────────────────────────────

    def list_devices(self, station_id: str, page_size: int = 50) -> list[dict[str, Any]]:
        """Return all devices under a station (paginated)."""
        devices: list[dict[str, Any]] = []
        page = 1
        total: int | None = None

        while True:
            data = self._post(
                API_DEVICE_LIST,
                {"page": page, "count": page_size, "stationId": station_id},
            )

            if data.get("code") not in (0, None):
                raise RuntimeError(
                    f"Device list error code={data.get('code')} "
                    f"message={data.get('message')}"
                )

            d = data.get("data") or {}
            total = d.get("total", total)
            batch = d.get("list") or []
            if not isinstance(batch, list):
                batch = []

            devices.extend(batch)

            if total is None:
                if len(batch) < page_size:
                    break
            else:
                if len(devices) >= int(total):
                    break
            if not batch:
                break
            page += 1

        return devices

    def fetch_device_details(self, device_id: str) -> dict[str, Any]:
        """Identity of one device, as the portal's own device card shows it.

        The device list carries a name and nothing else; this call adds the
        serial, the manufacturer, the rated power and the protocol, which is
        what ``DeviceInfo`` should carry instead of an id we invent.
        """
        response = self._get(API_DEVICE_DETAILS, {"deviceId": device_id})
        data = (response.get("data") or {}) if isinstance(response, dict) else {}
        return data if isinstance(data, dict) else {}

    # ─── Time-series (per device) ──────────────────────────────────────────────

    def last_sample_time(self, device_id: str) -> str | None:
        """Timestamp of the newest sample returned by the last fetch."""
        return self._sample_times.get(device_id)

    def fetch_rendered_keys(self, device_id: str) -> set[str]:
        """Keys the portal is willing to display for this device.

        ``attribute/group`` returns the whole protocol; the same call with
        ``category=1&renderIn=1`` returns only what the app shows on the device
        page.  That is the list the user sees, and therefore the list entities
        should follow — a field the portal never displays (pv2 on a single-MPPT
        unit, the DC rectification probe) must not become a sensor here."""
        response = self._get(
            API_ATTRIBUTE_GROUPS,
            {"deviceId": device_id, "category": 1, "renderIn": 1},
        )
        data = (response.get("data") or {}) if isinstance(response, dict) else {}
        groups = data.get("attributesGroups")
        if not isinstance(groups, list):
            return set()
        return {
            attribute["key"]
            for group in groups
            if isinstance(group, dict)
            for attribute in (group.get("attributes") or [])
            if isinstance(attribute, dict) and isinstance(attribute.get("key"), str)
        }

    def fetch_state_fields(self, device_id: str) -> dict[str, Any]:
        """Return the fields the device currently reports (state/latest).

        Used as a capability probe: the catalogue lists every attribute the
        *protocol* defines, which is a superset of what a given model wires up
        (a single-MPPT unit still lists pv2Voltage).  A field that never
        appears here is not reported by this device at all.
        """
        response = self._get(
            API_STATE_LATEST, {"deviceId": device_id, "dataSource": 1}
        )
        data = (response.get("data") or {}) if isinstance(response, dict) else {}
        fields = data.get("fields")
        return fields if isinstance(fields, dict) else {}

    def fetch_catalogue(self, device_id: str) -> dict[str, Any]:
        """Return the device attribute catalogue.

        This is the portal's own definition of what the device exposes: every
        attribute carries ``isStateAttribute`` / ``isConfigAttribute`` /
        ``isWritableConfigAttribute`` and, when relevant, its unit and enum
        values.  Returned raw; ``attributes.parse_catalogue`` turns it into
        entity specs.  Called once per device and cached by the caller.
        """
        return self._get(API_ATTRIBUTE_GROUPS, {"deviceId": device_id})

    def fetch_latest_data(
        self, device_id: str, keys: list[str] | None = None, since: str | None = None
    ) -> dict[str, Any]:
        """Fetch the latest readings for a device (last 1 hour).

        The historical time-series endpoint is the primary source.  Several
        inverter / WiFi-dongle firmware families never populate it, which leaves
        every realtime entity "unknown" even though the portal shows live data
        (issue #7).  For those devices we fall back to the live energy-flow
        endpoint and translate its field names onto the canonical sensor keys.
        """
        self._flow_cache.pop(device_id, None)
        latest_values = self._fetch_time_series_values(device_id, keys, since)

        flow_fields: dict[str, Any] | None = None
        missing = missing_realtime_keys(latest_values)
        # The loud diagnostics below are for devices with NO realtime data at
        # all.  A working device that merely lacks one key (an off-grid unit
        # never reporting feed-in) now also reaches the fallback, and must
        # not get a WARNING every poll for it.
        partial = has_realtime_values(latest_values)
        diag_level = logging.DEBUG if partial else logging.WARNING
        if missing:
            # Any gap, not only "everything missing": some firmware fills the
            # battery keys but none of the power keys (#35, #37), and the old
            # all-or-nothing test never ran the fallback for those.
            _LOGGER.debug(
                "SolarOfThings device %s: time-series missing %s; "
                "trying energy-flow fallback",
                device_id,
                missing,
            )
            try:
                fields = self.fetch_energy_flow(device_id)
            except TokenExpiredError:
                # Must reach the coordinator so it can start the re-auth flow.
                raise
            except EnergyFlowRuleNotConfiguredError as err:
                self._no_energy_flow.add(device_id)
                # A portal-side setup gap, not something a field mapping can
                # fix — but "no sensors, no warnings" (issue #21) looked
                # identical to a bug, so this needs to be loud by default.
                _LOGGER.log(
                    diag_level,
                    "SolarOfThings device %s: no energy-flow rule is configured "
                    "for this device in the Siseli portal (%s). Realtime sensors "
                    "will stay unavailable until an energy-flow rule is set up "
                    "for it there, or its historical time-series endpoint starts "
                    "returning data instead.",
                    device_id,
                    err,
                )
            except Exception as err:
                _LOGGER.debug(
                    "SolarOfThings device %s: energy-flow fallback unavailable: %s",
                    device_id,
                    err,
                )
            else:
                flow_fields = fields
                mapped = map_energy_flow_fields(fields)
                if mapped:
                    _LOGGER.debug(
                        "SolarOfThings device %s: energy-flow fallback resolved %s",
                        device_id,
                        sorted(mapped),
                    )
                    # Only fill gaps — never clobber a time-series reading.
                    # A key the time-series returned as None is a gap too
                    # (#35): setdefault() would have kept the None.
                    for key, value in mapped.items():
                        if _coerce_number(latest_values.get(key)) is None:
                            latest_values[key] = value
                elif fields:
                    # Unknown firmware variant: surface the field names so they
                    # can be added to ENERGY_FLOW_RULES from a bug report.
                    _LOGGER.log(
                        diag_level,
                        "SolarOfThings device %s: energy-flow returned %d field(s) "
                        "but none matched a known mapping. Please open an issue "
                        "with these key names: %s",
                        device_id,
                        len(fields),
                        sorted(fields),
                    )

        # The per-string split below reads the energy-flow payload; fetch it
        # only when the fallback did not already.
        flow_fields = self._ensure_energy_flow(device_id, flow_fields)

        # Dual-MPPT strings named pv*/pv2* (HPVINV04, #51).  Uses this poll's
        # energy-flow payload (fallback above, AC-output unit lookup or the
        # fetch above); costs no extra call.  Voltages only fill
        # gaps.  Powers replace the time-series values because the device's
        # own generationPower has confirmed pvPower is MPPT1, not the total.
        strings = split_pv_strings(
            flow_fields if flow_fields is not None else self._flow_cache.get(device_id)
        )
        for key in ("pvInputVoltage", "pv2InputVoltage"):
            if key in strings and _coerce_number(latest_values.get(key)) is None:
                latest_values[key] = strings[key]
        for key in ("pvInputPower", "pv1InputPower", "pv2InputPower"):
            if key in strings:
                latest_values[key] = strings[key]

        self._apply_derived_values(latest_values)

        # Last resort for attributes the device writes only when they change
        # (pvPower, batteryCapacity): the time series has no row for them in
        # most windows, but the live snapshot always carries the current value.
        if keys:
            missing = [key for key in keys if latest_values.get(key) is None]
            if missing:
                try:
                    snapshot = self.fetch_state_fields(device_id)
                except Exception as err:  # noqa: BLE001 — a gap fill must not fail a poll
                    _LOGGER.debug(
                        "SolarOfThings device %s: snapshot gap fill failed: %s",
                        device_id,
                        err,
                    )
                    snapshot = {}
                for key in missing:
                    field = snapshot.get(key)
                    if isinstance(field, dict) and field.get("value") is not None:
                        latest_values[key] = field["value"]

        return latest_values

    def _ensure_energy_flow(
        self, device_id: str, fields: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Make sure this poll has the energy-flow payload.

        The per-string split (``split_pv_strings``) reads it directly; when the
        time-series fallback already fetched it, this costs nothing.
        """
        if fields is not None:
            return fields
        cached = self._flow_cache.get(device_id)
        if cached is not None:
            return cached
        if device_id in self._no_energy_flow:
            return {}
        try:
            return self.fetch_energy_flow(device_id)
        except TokenExpiredError:
            raise
        except EnergyFlowRuleNotConfiguredError:
            self._no_energy_flow.add(device_id)
            return {}
        except Exception as err:  # noqa: BLE001 - the split is optional
            _LOGGER.debug(
                "SolarOfThings device %s: energy-flow unavailable: %s", device_id, err
            )
            return {}

    def _fetch_time_series_values(
        self,
        device_id: str,
        keys: list[str] | None = None,
        since: str | None = None,
    ) -> dict[str, Any]:
        """Return the latest value per key from the historical time-series API.

        ``since`` is the timestamp of the newest sample already processed.  It
        becomes ``fromTime``, so a five-minute poll asks for five minutes of
        data instead of an hour.  It is clamped to a day: a long outage must not
        turn one poll into a month of rows.
        """
        end_time = self._now()
        start_time = end_time - timedelta(hours=1)
        if since:
            parsed = _parse_sample_time(since)
            if parsed is not None:
                latest_allowed = end_time - timedelta(minutes=1)
                earliest_allowed = end_time - timedelta(days=1)
                start_time = min(max(parsed, earliest_allowed), latest_allowed)

        # Some inverter models (e.g. Siseli HPVINV02 / "Inverter Top One"
        # gather protocol) report these three metrics under different key
        # names than the vendor's documented API. Request both the
        # documented key and the known alternate, and prefer whichever the
        # device actually populates — keeps this working for devices that
        # use either naming instead of hardcoding one over the other.
        ALIAS_GROUPS = [
            ("pvInputPower", "pvPower"),
            ("acOutputActivePower", "outputActivePower"),
            ("batterySOC", "batteryCapacity"),
        ]

        default_keys = [
            "pvInputPower",
            "pvPower",
            "acOutputActivePower",
            "outputActivePower",
            "batteryDischargeCurrent",
            "batteryChargingCurrent",
            "batteryVoltage",
            "feedInPower",
            "batterySOC",
            "batteryCapacity",
            # Per-string PV and grid voltage (#9, #36). Confirmed on the
            # Victor 19.2 (#9) and in PR #29's time-series capture.
            "pv2InputPower",
            "pvInputVoltage",
            "pv2InputVoltage",
            "acInputVoltage",
        ]

        # Catalogue-driven callers pass the list of attributes their device
        # declares as readings; without one, the historical default applies.
        # (Assigning the defaults to `keys` would have clobbered the argument
        # before it was ever read.)
        keys = list(dict.fromkeys(keys or default_keys))

        request_body = {
            "deviceId": device_id,
            # Only the newest sample per key is used, and the series is sampled
            # every few minutes: 50 points cover several hours without asking
            # the API for 2000 rows per key on every poll.
            "count": 50,
            "page": 1,
            "fromTime": self._format_time(start_time),
            "toTime": self._format_time(end_time),
            "orderByTimeAsc": True,
            "keys": keys,
        }
        data = self._post(API_TIME_SERIES, request_body)

        if data.get("code") not in (0, None):
            raise RuntimeError(
                f"Timeseries error code={data.get('code')} "
                f"message={data.get('message')}"
            )

        payload_data = (data.get("data") or {}).get("payload") or {}
        fields = payload_data.get("fields") or {}

        # The payload carries one timestamp per column, shared by every field.
        stamps = payload_data.get("timeSeries") or []
        newest = stamps[-1] if stamps else None
        if isinstance(newest, str) and newest:
            self._sample_times[device_id] = newest

        latest_values: dict[str, Any] = {}
        for key, arr in fields.items():
            if not isinstance(arr, list) or not arr:
                continue
            # The series is sparse: the newest sample can be null while older
            # ones in the same window carry a value (#35 did the same for the
            # energy-flow gap fill).
            value = next((item for item in reversed(arr) if item is not None), None)
            latest_values[key] = value

        # Some inverter models (e.g. Siseli HPVINV02) report pvInputPower,
        # acOutputActivePower and batterySOC under an alternate key name
        # instead of the documented one. Prefer the canonical key when the
        # device populates it; fall back to the alternate otherwise.
        aliased_keys: set[str] = set()
        for canonical, alternate in ALIAS_GROUPS:
            if latest_values.get(canonical) is None and latest_values.get(alternate) is not None:
                latest_values[canonical] = latest_values[alternate]
                aliased_keys.add(canonical)
            latest_values.pop(alternate, None)

        # Dual-MPPT firmware (Victor 19.2, #9) reports pvInputPower as PV1
        # ONLY — the portal labels it "PV1 Input Power" — with the second
        # string in pv2InputPower, same unit. PV Input Power is the total, so
        # add PV2 in; keep PV1 as its own sensor. Skipped when PV came from
        # the pvPower alias, which is already a device total (HPVINV02).
        if "pvInputPower" not in aliased_keys:
            pv1 = _coerce_number(latest_values.get("pvInputPower"))
            if pv1 is not None:
                latest_values["pv1InputPower"] = pv1
                pv2 = _coerce_number(latest_values.get("pv2InputPower"))
                if pv2 is not None:
                    latest_values["pvInputPower"] = pv1 + pv2

        # Unit normalisation: acOutputActivePower → W.  The time-series
        # endpoint sends bare numbers with no unit tag, and the key is kW on
        # most firmware but already W on others (Datouboss JC-5052, #42), so
        # the factor comes from the device's tagged energy-flow payload; kW is
        # assumed only when that tag is unavailable (the historic behaviour).
        # pvInputPower is W under the documented key on every device this
        # integration already supports (pinned by
        # test_working_device_is_unaffected) but kW when it arrived via the
        # pvPower alias (confirmed on HPVINV02) — convert only in that case,
        # so devices that were already working are unaffected.
        if "acOutputActivePower" in latest_values:
            converted = _coerce_number(latest_values["acOutputActivePower"])
            if converted is not None:
                latest_values["acOutputActivePower"] = (
                    converted * self._ac_output_unit_scale(device_id)
                )

        if "pvInputPower" in aliased_keys:
            converted = _coerce_number(latest_values["pvInputPower"])
            if converted is not None:
                latest_values["pvInputPower"] = converted * 1000.0

        return latest_values

    def _ac_output_unit_scale(self, device_id: str) -> float:
        """Return the factor that turns time-series acOutputActivePower into W.

        Looked up once per device from the energy-flow payload's ``unit`` tag
        for the same key ("W" on the JC-5052 in #42, "kW" on the Gospower in
        #41).  Without a usable tag the historic kW assumption is kept, so
        devices that were already correct are unaffected.  A transport error
        is not cached, so the lookup is retried on the next poll.
        """
        cached = self._ac_output_scale.get(device_id)
        if cached is not None:
            return cached
        try:
            self.fetch_energy_flow(device_id)
        except TokenExpiredError:
            raise
        except EnergyFlowRuleNotConfiguredError:
            self._ac_output_scale[device_id] = 1000.0
        except Exception as err:  # noqa: BLE001 - diagnostic only
            _LOGGER.debug(
                "SolarOfThings device %s: AC output unit lookup failed: %s",
                device_id,
                err,
            )
            return 1000.0
        return self._ac_output_scale.setdefault(device_id, 1000.0)

    def fetch_energy_flow(self, device_id: str) -> dict[str, Any]:
        """Return the live energy-flow ``fields`` mapping for a device.

        Fallback source for firmware that never populates the time-series
        endpoint (issue #7).  Returns an empty dict when the endpoint responds
        without field data, so "no data" and "unsupported" behave identically.
        """
        data = self._get(
            API_ENERGY_FLOW, {"deviceId": device_id, "dataSource": 1}, allow_error_codes=True
        )

        code = data.get("code")
        if code not in (0, None, "0"):
            message = data.get("message") or data.get("msg")
            if code in (70132, "70132"):
                raise EnergyFlowRuleNotConfiguredError(
                    f"Energy-flow error code={code} message={message}"
                )
            raise RuntimeError(f"Energy-flow error code={code} message={message}")

        payload = data.get("data") or {}
        if not isinstance(payload, dict):
            return {}
        state = payload.get("deviceAttributeState") or {}
        fields = state.get("fields") if isinstance(state, dict) else None
        if not isinstance(fields, dict):
            # Tolerate the values being nested directly under data.fields.
            fields = payload.get("fields")
        if not isinstance(fields, dict):
            fields = {}
        # Remember this device's unit for acOutputActivePower (#42).  The
        # JC-5052 has no acOutputActivePower block at all: its time-series
        # value arrives via the outputActivePower alias, which energy-flow
        # tags "W" (as is loadActivePower, the same quantity).  Take the tag
        # from the first of these keys that carries one; acOutputActivePower
        # wins, so devices that tag it are unaffected.
        unit = None
        for unit_key in _AC_OUTPUT_UNIT_KEYS:
            raw = fields.get(unit_key)
            tag = raw.get("unit") if isinstance(raw, dict) else None
            if isinstance(tag, str) and tag.strip().lower() in _POWER_UNIT_SCALE:
                unit = tag
                break
        if isinstance(unit, str) and unit.strip().lower() in _POWER_UNIT_SCALE:
            scale = _POWER_UNIT_SCALE[unit.strip().lower()]
            if self._ac_output_scale.get(device_id) != scale:
                _LOGGER.debug(
                    "SolarOfThings device %s: acOutputActivePower unit is %s",
                    device_id,
                    unit,
                )
            self._ac_output_scale[device_id] = scale
        else:
            self._ac_output_scale.setdefault(device_id, 1000.0)
        merged = _flatten_flow_cards(payload, fields)
        self._flow_cache[device_id] = merged
        return merged

    @staticmethod
    def _apply_derived_values(latest_values: dict[str, Any]) -> None:
        """Compute values the API does not report directly.

        Gap-filling only: when a source such as the energy-flow fallback already
        supplied a real measurement, it is kept rather than overwritten with an
        estimate.  On the time-series path none of these keys are ever returned
        by the API, so every one of them is still derived exactly as before.
        """
        # Battery power is only estimated when ALL three inputs are real
        # readings.  Treating a missing current as 0 A published a confident
        # 0 W while the battery was charging at ~800 W (Datouboss JC-5052,
        # #42: discharge current 0, charging current never reported).  An
        # unknown sensor is honest; a fabricated 0 W poisons statistics.
        if latest_values.get("batteryPower") is None:
            voltage = _coerce_number(latest_values.get("batteryVoltage"))
            discharge = _coerce_number(latest_values.get("batteryDischargeCurrent"))
            charge = _coerce_number(latest_values.get("batteryChargingCurrent"))
            if None not in (voltage, discharge, charge):
                latest_values["batteryPower"] = (discharge - charge) * voltage
            else:
                latest_values["batteryPower"] = None

        ac_output = _coerce_number(latest_values.get("acOutputActivePower")) or 0.0

        if latest_values.get("loadPower") is None:
            latest_values["loadPower"] = ac_output

        # Same rule for the grid-import estimate: it balances AC output
        # against PV and battery, so with battery power unknown the result
        # would be an invented number.  Devices that report a measured grid
        # value (mains power, or acInputPower — Gospower, #41) never reach
        # this estimate.
        if latest_values.get("gridPower") is None:
            battery_power = _coerce_number(latest_values.get("batteryPower"))
            if battery_power is None:
                latest_values["gridPower"] = None
            else:
                pv_power = _coerce_number(latest_values.get("pvInputPower")) or 0.0
                feed_in = _coerce_number(latest_values.get("feedInPower")) or 0.0
                latest_values["gridPower"] = max(
                    0.0, ac_output - pv_power + battery_power + feed_in
                )

    # ─── Monthly summary (station) ─────────────────────────────────────────────

    def fetch_monthly_summary(self, station_id: str) -> dict[str, Any]:
        """Fetch monthly PV summary for the current month."""
        now = self._now()
        year = now.year
        month_key = f"{year}-{str(now.month).zfill(2)}"

        resp = self._request(
            "POST",
            f"{API_BASE_URL}{API_MONTHLY_SUMMARY}"
            f"?stationId={station_id}&summaryCategoryKey=pvInverterElectricityQuantityClass",
            json_body={"time": str(year)},
        )
        data = self._parse(resp)

        result = parse_monthly_summary(data, month_key)
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "SolarOfThings station %s: monthly summary properties %s",
                station_id,
                _describe_summary_properties(data, month_key),
            )
        _LOGGER.debug(
            "SolarOfThings station %s: monthly summary %s -> %s",
            station_id,
            month_key,
            result,
        )

        # Keys confirmed on the owner's Sumry stations (2026-10-15 capture),
        # all kWh.  Anything missing reads UNKNOWN, never 0: a fabricated
        # 0 kWh is written into long-term statistics and cannot be removed.
        def _first(*keys: str) -> float | None:
            for key in keys:
                number = _coerce_number(result.get(key))
                if number is not None:
                    return number
            return None

        monthly: dict[str, Any] = {
            "monthly_pv_generated": _first("pvGeneratedEnergy"),
            "monthly_grid_import": _first("buyElectricityQuantity"),
            "monthly_total_consumption": _first(*MONTHLY_CONSUMPTION_KEYS),
        }
        pv = monthly["monthly_pv_generated"]
        load = monthly["monthly_total_consumption"]
        monthly["monthly_solar_percentage"] = (
            round(100.0 * pv / load, 1) if pv is not None and load else None
        )
        # This year's PV comes from the same yearly response: sum of its
        # real monthly points (#45).
        monthly["yearly_pv_generated"] = sum_real_points(data, "pvGeneratedEnergy")
        monthly.update(self._fetch_period_pv(station_id, now))
        return monthly

    def _summary(self, path: str, station_id: str, body: dict[str, Any] | None) -> Any:
        """POST one station summary endpoint; raise on a portal error code."""
        self._ensure_token_valid()
        url = (
            f"{API_BASE_URL}{path}?stationId={station_id}"
            f"&summaryCategoryKey={SUMMARY_CATEGORY}"
        )
        resp = self._request("POST", url, json_body=body or {})
        data = self._parse(resp)
        if data.get("code") not in (0, None):
            raise RuntimeError(
                f"Summary error code={data.get('code')} message={data.get('message')}"
            )
        return data

    def _fetch_period_pv(self, station_id: str, now: datetime) -> dict[str, Any]:
        """Today's and lifetime PV energy for a station (#45).

        Today = this day's point in the month summary; lifetime = sum of the
        real yearly points in the total summary.  Each read is independent:
        a failure leaves that sensor unknown and never breaks the monthly ones.
        """
        out: dict[str, Any] = {"daily_pv_generated": None, "lifetime_pv_generated": None}
        day_key = now.strftime("%Y-%m-%d")
        try:
            data = self._summary(API_SUMMARY_MONTHLY, station_id, {"time": now.strftime("%Y-%m")})
            if _LOGGER.isEnabledFor(logging.DEBUG):
                _LOGGER.debug(
                    "SolarOfThings station %s: daily summary properties %s",
                    station_id, _describe_summary_properties(data, day_key),
                )
            out["daily_pv_generated"] = _coerce_number(
                parse_monthly_summary(data, day_key).get("pvGeneratedEnergy")
            )
        except TokenExpiredError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("SolarOfThings station %s: daily summary failed: %s", station_id, err)
        try:
            data = self._summary(API_SUMMARY_TOTAL, station_id, None)
            if _LOGGER.isEnabledFor(logging.DEBUG):
                _LOGGER.debug(
                    "SolarOfThings station %s: total summary properties %s",
                    station_id, _describe_summary_properties(data, str(now.year)),
                )
            out["lifetime_pv_generated"] = sum_real_points(data, "pvGeneratedEnergy")
        except TokenExpiredError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("SolarOfThings station %s: total summary failed: %s", station_id, err)
        return out

    # ─── Device settings ───────────────────────────────────────────────────────
    # The remote config endpoints require only a plain IOT-Token header (which the
    # session already carries) and pass deviceId as a URL query parameter rather
    # than in the JSON body.

    def _write_setting(self, device_id: str, key: str, value: Any) -> None:
        """Write a single device setting key=value via the remote config write API."""
        url = f"{API_BASE_URL}{API_SETTINGS_SET}?deviceId={device_id}"
        payload = {"deviceId": device_id, "key": key, "value": value}
        # retry=False: the write endpoint has no idempotency key.
        resp = self._request("POST", url, json_body=payload, retry=False)
        data = self._parse(resp)
        if data.get("code") not in (0, None):
            raise RuntimeError(
                f"Settings write error code={data.get('code')} "
                f"message={data.get('message')} (key={key})"
            )

    def get_device_settings(self, device_id: str) -> dict[str, Any]:
        """Fetch the cached device settings from the remote config API.

        Returns a flat dict of {settingKey: settingObject} where each value
        contains at least 'key', 'value', and 'valueDisplay' fields.
        The endpoint accepts a plain IOT-Token header (no IOT-Open-Sign).
        """
        url = f"{API_BASE_URL}{API_SETTINGS_GET}?deviceId={device_id}"
        resp = self._request("POST", url, json_body={})
        data = self._parse(resp)
        if data.get("code") not in (0, None):
            raise RuntimeError(
                f"Settings fetch error code={data.get('code')} "
                f"message={data.get('message')}"
            )
        return data.get("data") or {}

    # Alias used by the coordinator in __init__.py
    fetch_settings = get_device_settings

    def update_device_settings(self, device_id: str, settings: dict[str, Any]) -> None:
        """Write multiple settings (one API call per key)."""
        for key, value in settings.items():
            self._write_setting(device_id, key, value)

    # ─── Convenience control helpers (called by select.py / switch.py) ─────────
    # Key names are the real device attribute keys returned by get_device_settings.
    # Output Source Priority:   USO=0, SUB=1, SBU=2
    # Charger Source Priority:  CSO=0, SNU=1, OSO=2
    # batteryPowerLimitingSetting: 0=OFF, 1=ON  (GRID switch)
    # acInputRangeSetting:         0=Appliance, 1=UPS

    # Operating-mode select maps HA option strings to integer values
    _OUTPUT_MODE_MAP: dict[str, int] = {
        "Utility First (USO)": 0,
        "Solar First (SUB)": 1,
        "Solar+Battery First (SBU)": 2,
    }
    _OUTPUT_MODE_REVERSE: dict[int, str] = {v: k for k, v in _OUTPUT_MODE_MAP.items()}

    # Charger-priority select
    _CHARGER_PRIORITY_MAP: dict[str, int] = {
        "Solar + Utility (CSO)": 0,
        "Solar First (SNU)": 1,
        "Solar Only (OSO)": 2,
    }
    _CHARGER_PRIORITY_REVERSE: dict[int, str] = {v: k for k, v in _CHARGER_PRIORITY_MAP.items()}

    def _resolve_write_key(self, canonical: str, settings: dict[str, Any] | None) -> str:
        """Return the actual writable-config key name to send for `canonical`.

        Falls back to the canonical name itself when `settings` wasn't passed
        or resolves to nothing — this keeps every device that already worked
        before #18 sending exactly the same key it always has.
        """
        if settings is None:
            return canonical
        return resolve_setting_key(settings, canonical) or canonical

    def set_operating_mode(
        self, device_id: str, mode: str, settings: dict[str, Any] | None = None
    ) -> None:
        """Set Output Source Priority.  mode is one of _OUTPUT_MODE_MAP keys.

        `settings` is the coordinator's cached get_device_settings() result;
        pass it so a device whose firmware exposes this control under a
        different key name (e.g. FCHAO's `setOutputSourcePriority`, #18) gets
        the working key instead of the documented one.
        """
        value = self._OUTPUT_MODE_MAP.get(mode)
        if value is None:
            raise ValueError(f"Unknown operating mode: {mode!r}. "
                             f"Valid options: {list(self._OUTPUT_MODE_MAP)!r}")
        key = self._resolve_write_key("outputSourcePrioritySetting", settings)
        self._write_setting(device_id, key, value)

    def set_battery_priority(
        self, device_id: str, mode: str, settings: dict[str, Any] | None = None
    ) -> None:
        """Set Charger Source Priority.  mode is one of _CHARGER_PRIORITY_MAP keys."""
        value = self._CHARGER_PRIORITY_MAP.get(mode)
        if value is None:
            raise ValueError(f"Unknown battery priority: {mode!r}. "
                             f"Valid options: {list(self._CHARGER_PRIORITY_MAP)!r}")
        key = self._resolve_write_key("chargerSourcePrioritySetting", settings)
        self._write_setting(device_id, key, value)

    def set_grid_charging(
        self, device_id: str, enabled: bool, settings: dict[str, Any] | None = None
    ) -> None:
        """Set AC Input Range: Appliance (0, grid charging allowed) / UPS (1, bypass)."""
        key = self._resolve_write_key("acInputRangeSetting", settings)
        self._write_setting(device_id, key, 0 if enabled else 1)

    def set_grid_feed_in(
        self, device_id: str, enabled: bool, settings: dict[str, Any] | None = None
    ) -> None:
        """Enable or disable the GRID grid switch (batteryPowerLimitingSetting)."""
        key = self._resolve_write_key("batteryPowerLimitingSetting", settings)
        self._write_setting(device_id, key, 1 if enabled else 0)

    def set_backup_mode(
        self, device_id: str, enabled: bool, settings: dict[str, Any] | None = None
    ) -> None:
        """Set Output Source Priority to SBU (backup/off-grid priority) when True,
        or SUB (solar-first, grid-supplemented) when False."""
        value = 2 if enabled else 1   # SBU=2 (battery before grid), SUB=1
        key = self._resolve_write_key("outputSourcePrioritySetting", settings)
        self._write_setting(device_id, key, value)

    def set_battery_charge_limit(
        self, device_id: str, percent: int, settings: dict[str, Any] | None = None
    ) -> None:
        """Set battery charge limit (0–100 %)."""
        key = self._resolve_write_key("batteryChargeLimit", settings)
        self._write_setting(device_id, key, percent)

    def set_max_charging_current(
        self, device_id: str, amps: int, settings: dict[str, Any] | None = None
    ) -> None:
        """Set the total charging current limit in amps."""
        key = self._resolve_write_key("maximumChargingCurrentSetting", settings)
        self._write_setting(device_id, key, int(amps))

    def set_max_mains_charging_current(
        self, device_id: str, amps: int, settings: dict[str, Any] | None = None
    ) -> None:
        """Set the charging current limit drawn from the mains, in amps."""
        key = self._resolve_write_key("maximumMainsChargingCurrentSetting", settings)
        self._write_setting(device_id, key, int(amps))

    def set_charging_window(
        self, device_id: str, window: str, settings: dict[str, Any] | None = None
    ) -> None:
        """Set the AC charging window as "HH:MM~HH:MM" ("00:00~00:00" disables it)."""
        key = self._resolve_write_key("acChargingTime", settings)
        self._write_setting(device_id, key, window)

    def set_grid_feeding_window(
        self, device_id: str, window: str, settings: dict[str, Any] | None = None
    ) -> None:
        """Set the grid feed-in window as "HH:MM~HH:MM"."""
        key = self._resolve_write_key("batteryEnergyGridFeedingTime", settings)
        self._write_setting(device_id, key, window)

    def set_battery_discharge_limit(
        self, device_id: str, percent: int, settings: dict[str, Any] | None = None
    ) -> None:
        """Set battery discharge limit / minimum SOC (0–100 %)."""
        key = self._resolve_write_key("batteryDischargeLimit", settings)
        self._write_setting(device_id, key, percent)

    def set_grid_charge_limit(
        self, device_id: str, watts: int, settings: dict[str, Any] | None = None
    ) -> None:
        """Set maximum grid charge power (0–5000 W)."""
        key = self._resolve_write_key("gridChargeLimit", settings)
        self._write_setting(device_id, key, watts)

    def list_stations(self) -> list[dict[str, str]]:
        """Return the account's stations as [{"id": ..., "name": ...}].

        ``POST /apis/station/list`` is what the portal's own JS calls after
        login; found and verified by the #42 reporter.  Lets the config flow
        offer a dropdown instead of making users dig the Station ID out of
        DevTools — the step most of them get wrong (#14, #42: a DTU-ID or
        serial number entered instead).
        """
        data = self._post(API_STATION_LIST, {"page": 1, "count": 50})
        if data.get("code") not in (0, None, "0"):
            raise RuntimeError(
                f"Station list error code={data.get('code')} "
                f"message={data.get('message')}"
            )
        payload = data.get("data") or {}
        items = payload.get("list") if isinstance(payload, dict) else payload
        stations: list[dict[str, str]] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("id") in (None, ""):
                continue
            station_id = str(item["id"])
            stations.append({"id": station_id, "name": str(item.get("name") or station_id)})
        return stations

    def test_connection(self, station_id: str) -> bool:
        """Return True if we can reach the device-list endpoint successfully."""
        try:
            devices = self.list_devices(station_id, page_size=1)
            return True
        except Exception as err:
            _LOGGER.error("SolarOfThings: connection test failed: %s", err)
            return False
