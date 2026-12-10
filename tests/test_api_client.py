"""The API client against a mocked HTTP transport.

Nothing here touches the network: a fake session answers from a routing table
keyed by endpoint, and records every request, so each test can assert both what
the client sent and what it made of the answer.

The transport's own retry/backoff rules live in ``test_transport.py``; this
file is about the API surface on top — auth, paging, payload shapes, settings.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from custom_components.solar_of_things.api import (
    ApiError,
    AuthenticationError,
    EnergyFlowRuleNotConfiguredError,
    InvalidResponseError,
    NetworkError,
    SolarOfThingsAPI,
    TokenExpiredError,
)
from custom_components.solar_of_things.api.const import (
    API_ATTRIBUTE_GROUPS,
    API_DEVICE_DETAILS,
    API_DEVICE_LIST,
    API_ENERGY_FLOW,
    API_LOGIN,
    API_REFRESH_TOKEN,
    API_SETTINGS_GET,
    API_SETTINGS_SET,
    API_STATE_LATEST,
    API_TIME_SERIES,
)


class FakeResponse:
    def __init__(self, status: int = 200, body=None, headers=None) -> None:
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.url = "https://solar.siseli.com/apis/test"

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


class FakeSession:
    """Answers by endpoint suffix and remembers what was sent."""

    def __init__(self, routes) -> None:
        self.routes = list(routes)
        self.calls: list[dict] = []
        self.headers: dict[str, str] = {}

    def request(self, method, url, **kwargs):
        record = {
            "method": method,
            "url": url,
            "json": kwargs.get("json"),
            "data": kwargs.get("data"),
            "params": kwargs.get("params"),
            "headers": dict(kwargs.get("headers") or {}),
        }
        self.calls.append(record)
        path = url.split("?")[0]
        for suffix, answer in self.routes:
            if path.endswith(suffix):
                return answer(record) if callable(answer) else answer
        return FakeResponse(404, {"code": 404, "message": "no route"})


def _api(routes, *, mode="legacy") -> SolarOfThingsAPI:
    if mode == "password":
        api = SolarOfThingsAPI(user_id="lukasz", password="pw")
    else:
        api = SolarOfThingsAPI(iot_token="token-1")
    api.session = FakeSession(routes)
    return api


def _ok(data):
    return FakeResponse(200, {"code": 0, "message": "Success", "data": data})


def _series(fields, stamps=("2026-12-09T21:00:00.000Z",)):
    return _ok({"payload": {"fields": fields, "timeSeries": list(stamps)}})


# ─── Authentication ────────────────────────────────────────────────────────────

def test_login_sends_the_hashed_password_and_stores_the_tokens():
    api = _api(
        [(API_LOGIN, _ok({"accessToken": "A1", "refreshToken": "R1"}))],
        mode="password",
    )
    with patch(
        "custom_components.solar_of_things.api.client._make_signed_headers",
        return_value={"IOT-Open-Sign": "signed"},
    ):
        api.login()

    # Login posts raw bytes (the signature covers the exact body), and the
    # password travels as MD5 hex — the portal rejects plaintext with code 7.
    sent = json.loads(api.session.calls[0]["data"])
    assert sent["account"] == "lukasz"
    assert sent["password"] == hashlib.md5(b"pw").hexdigest()
    assert "pw" not in sent["password"]
    assert api.access_token == "A1"
    assert api.refresh_token == "R1"


def test_login_rejects_bad_credentials():
    api = _api([(API_LOGIN, FakeResponse(200, {"code": 7, "message": "bad password"}))], mode="password")
    with patch(
        "custom_components.solar_of_things.api.client._make_signed_headers",
        return_value={},
    ):
        with pytest.raises(AuthenticationError):
            api.login()


def test_login_without_an_access_token_is_an_error():
    api = _api([(API_LOGIN, _ok({"refreshToken": "R1"}))], mode="password")
    with patch(
        "custom_components.solar_of_things.api.client._make_signed_headers",
        return_value={},
    ):
        with pytest.raises(AuthenticationError):
            api.login()


def test_data_requests_carry_the_iot_token_header():
    api = _api([(API_DEVICE_DETAILS, _ok({"serialNumber": "s"}))])
    api.fetch_device_details("dev-1")

    assert api.session.calls[0]["headers"]["IOT-Token"] == "token-1"


def test_an_expiring_token_is_refreshed_before_the_request():
    api = _api(
        [
            (API_REFRESH_TOKEN, _ok({"accessToken": "A2", "refreshToken": "R2"})),
            (API_DEVICE_DETAILS, _ok({"serialNumber": "s"})),
        ]
    )
    api._refresh_token = "R1"
    api._access_expires = datetime.now(timezone.utc) + timedelta(seconds=30)

    api.fetch_device_details("dev-1")

    assert [c["url"].endswith(API_REFRESH_TOKEN) for c in api.session.calls] == [True, False]
    assert api.access_token == "A2"


def test_a_rejected_refresh_token_asks_for_reauth():
    api = _api([(API_REFRESH_TOKEN, FakeResponse(401, {"code": 401}))])
    api._refresh_token = "R1"
    api._access_expires = datetime.now(timezone.utc) + timedelta(seconds=30)

    with pytest.raises(TokenExpiredError):
        api.fetch_device_details("dev-1")


# ─── Device list ───────────────────────────────────────────────────────────────

def test_the_device_list_is_paginated_until_the_total_is_reached():
    pages = {
        1: _ok({"total": 3, "list": [{"id": "a"}, {"id": "b"}]}),
        2: _ok({"total": 3, "list": [{"id": "c"}]}),
    }
    api = _api([(API_DEVICE_LIST, lambda call: pages[call["json"]["page"]])])

    devices = api.list_devices("station-1", page_size=2)

    assert [d["id"] for d in devices] == ["a", "b", "c"]
    assert [c["json"]["page"] for c in api.session.calls] == [1, 2]


def test_a_device_list_error_is_an_api_error():
    api = _api([(API_DEVICE_LIST, FakeResponse(200, {"code": 500, "message": "boom"}))])

    with pytest.raises(ApiError) as err:
        api.list_devices("station-1")

    assert err.value.code == 500


# ─── Time series ───────────────────────────────────────────────────────────────

def test_the_window_starts_at_the_last_sample_the_client_saw():
    api = SolarOfThingsAPI(iot_token="token-1", time_zone="UTC")
    api.session = FakeSession([(API_TIME_SERIES, _series({"batteryVoltage": [27.1]}))])
    since_dt = datetime.now(timezone.utc) - timedelta(minutes=5)
    since = since_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    api.fetch_latest_data("dev-1", ["batteryVoltage"], since)

    body = api.session.calls[0]["json"]
    from_time = datetime.fromisoformat(body["fromTime"])
    assert abs((from_time - since_dt).total_seconds()) <= 60
    assert body["count"] == 50
    assert body["orderByTimeAsc"] is True


def test_the_newest_non_null_value_wins():
    api = _api([(API_TIME_SERIES, _series({"batteryVoltage": [26.9, None, 27.1]}))])

    values = api.fetch_latest_data("dev-1", ["batteryVoltage"])

    assert values["batteryVoltage"] == 27.1
    assert api.last_sample_time("dev-1") is not None


def test_alternate_key_names_are_aliased_and_kw_is_converted():
    api = _api(
        [
            (
                API_TIME_SERIES,
                _series({"pvPower": [1.5], "outputActivePower": [1.1], "batteryCapacity": [77]}),
            ),
            (API_ENERGY_FLOW, _ok({"deviceAttributeState": {"fields": {}}})),
        ]
    )

    values = api.fetch_latest_data("dev-1", ["pvPower", "outputActivePower", "batteryCapacity"])

    assert values["pvInputPower"] == 1500.0        # kW → W on the alias path
    assert values["batterySOC"] == 77
    assert "pvPower" not in values


def test_the_ac_output_unit_is_learned_once_and_cached():
    flow = _ok(
        {
            "deviceAttributeState": {
                "fields": {"acOutputActivePower": {"unit": "W", "value": 976}}
            }
        }
    )
    # All three device-reported probe keys are present, so no gap-fill fallback
    # runs: the only reason to call the energy-flow endpoint here is the unit.
    api = _api(
        [
            (
                API_TIME_SERIES,
                _series(
                    {
                        "acOutputActivePower": [976],
                        "pvInputPower": [0],
                        "batterySOC": [80],
                    }
                ),
            ),
            (API_ENERGY_FLOW, flow),
        ]
    )

    assert api.fetch_latest_data("dev-1", ["acOutputActivePower"])["acOutputActivePower"] == 976.0
    assert api.fetch_latest_data("dev-1", ["acOutputActivePower"])["acOutputActivePower"] == 976.0
    flow_calls = [c for c in api.session.calls if c["url"].endswith(API_ENERGY_FLOW)]
    assert len(flow_calls) == 1
    assert api._ac_output_scale["dev-1"] == 1.0


def test_a_key_missing_from_the_window_is_filled_from_the_snapshot():
    api = _api(
        [
            (API_TIME_SERIES, _series({"batteryVoltage": [27.0]})),
            (API_STATE_LATEST, _ok({"fields": {"batteryCapacity": {"value": 100}}})),
            (API_ENERGY_FLOW, _ok({"deviceAttributeState": {"fields": {}}})),
        ]
    )

    values = api.fetch_latest_data("dev-1", ["batteryVoltage", "batteryCapacity"])

    assert values["batteryVoltage"] == 27.0
    assert values["batteryCapacity"] == 100


def test_a_snapshot_failure_does_not_fail_the_poll():
    api = _api(
        [
            (API_TIME_SERIES, _series({"batteryVoltage": [27.0]})),
            (API_STATE_LATEST, FakeResponse(500, {"code": 500})),
            (API_ENERGY_FLOW, _ok({"deviceAttributeState": {"fields": {}}})),
        ]
    )

    values = api.fetch_latest_data("dev-1", ["batteryVoltage", "batteryCapacity"])

    assert values["batteryVoltage"] == 27.0


# ─── Settings ──────────────────────────────────────────────────────────────────

def test_settings_are_returned_keyed_by_their_api_name():
    api = _api(
        [
            (
                API_SETTINGS_GET,
                _ok({"maximumChargingCurrentSetting": {"key": "maximumChargingCurrentSetting", "value": 50}}),
            )
        ]
    )

    settings = api.get_device_settings("dev-1")

    assert settings["maximumChargingCurrentSetting"]["value"] == 50


def test_a_write_sends_the_key_and_the_value():
    api = _api([(API_SETTINGS_SET, _ok(None))])

    api._write_setting("dev-1", "maximumChargingCurrentSetting", 0)

    body = api.session.calls[0]["json"]
    assert body == {"deviceId": "dev-1", "key": "maximumChargingCurrentSetting", "value": 0}


def test_a_write_is_never_retried_on_a_server_error():
    api = _api([(API_SETTINGS_SET, FakeResponse(502, None))])

    with pytest.raises(NetworkError):
        api._write_setting("dev-1", "maximumChargingCurrentSetting", 10)

    assert len(api.session.calls) == 1


def test_a_rejected_writes_carries_the_api_code():
    api = _api([(API_SETTINGS_SET, FakeResponse(200, {"code": 70134, "message": "Config attribute not exists"}))])

    with pytest.raises(ApiError) as err:
        api._write_setting("dev-1", "batteryTypeSetting", 1)

    assert err.value.code == 70134


# ─── Metadata ──────────────────────────────────────────────────────────────────

def test_device_details_are_returned_as_the_portal_sends_them():
    api = _api(
        [
            (
                API_DEVICE_DETAILS,
                _ok(
                    {
                        "serialNumber": "2703487934-1",
                        "deviceManufacturerName": "Inverter Top One",
                        "ratedPower": 4.0,
                    }
                ),
            )
        ]
    )

    details = api.fetch_device_details("dev-1")

    assert details["deviceManufacturerName"] == "Inverter Top One"


def test_the_catalogue_is_requested_for_one_device():
    api = _api([(API_ATTRIBUTE_GROUPS, _ok({"attributesGroups": []}))])

    api.fetch_catalogue("dev-1")

    assert api.session.calls[0]["params"]["deviceId"] == "dev-1"


# ─── Energy flow ───────────────────────────────────────────────────────────────

def test_a_missing_energy_flow_rule_has_its_own_error():
    api = _api([(API_ENERGY_FLOW, FakeResponse(200, {"code": 70132, "message": "rule not exists"}))])

    with pytest.raises(EnergyFlowRuleNotConfiguredError):
        api.fetch_energy_flow("dev-1")


def test_an_html_error_page_is_reported_as_an_invalid_response():
    api = _api([(API_DEVICE_DETAILS, FakeResponse(200, None))])

    with pytest.raises(InvalidResponseError):
        api.fetch_device_details("dev-1")
