"""Transport behaviour: retries, response validation, error types.

These tests never touch the network: a fake session answers with the statuses
and bodies the API is known to produce.
"""
from __future__ import annotations

import requests

from custom_components.solar_of_things.api import (
    ApiError,
    InvalidResponseError,
    NetworkError,
    RateLimitError,
    SolarOfThingsAPI,
    _mask_account,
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
            raise ValueError("no json")
        return self._body


class FakeSession:
    def __init__(self, responses) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _api(responses) -> SolarOfThingsAPI:
    api = SolarOfThingsAPI(iot_token="t")
    api.session = FakeSession(responses)
    return api


def test_parse_accepts_a_well_formed_body():
    body = SolarOfThingsAPI._parse(FakeResponse(body={"code": 0, "data": {"a": 1}}))
    assert body["data"] == {"a": 1}


def test_parse_raises_on_a_non_zero_code():
    try:
        SolarOfThingsAPI._parse(FakeResponse(body={"code": 70134, "message": "Config attribute not exists"}))
    except ApiError as err:
        assert err.code == 70134
        assert "Config attribute not exists" in str(err)
    else:
        raise AssertionError("ApiError not raised")


def test_parse_raises_on_a_non_json_body():
    try:
        SolarOfThingsAPI._parse(FakeResponse(body=None))
    except InvalidResponseError:
        pass
    else:
        raise AssertionError("InvalidResponseError not raised")


def test_parse_raises_on_a_non_dict_body():
    try:
        SolarOfThingsAPI._parse(FakeResponse(body=[1, 2, 3]))
    except InvalidResponseError:
        pass
    else:
        raise AssertionError("InvalidResponseError not raised")


def test_allow_error_codes_returns_the_body():
    body = SolarOfThingsAPI._parse(
        FakeResponse(body={"code": 70132}), allow_error_codes=True
    )
    assert body["code"] == 70132


def test_a_server_error_is_retried_once_more():
    api = _api([FakeResponse(503), FakeResponse(body={"code": 0, "data": []})])
    api.session._responses[0].headers = {"Retry-After": "0"}

    response = api._request("GET", "https://solar.siseli.com/apis/test", auth=False)

    assert response.status_code == 200
    assert len(api.session.calls) == 2


def test_a_rate_limit_keeps_its_retry_after():
    api = _api([FakeResponse(429, headers={"Retry-After": "0"})] * 3)

    try:
        api._request("GET", "https://solar.siseli.com/apis/test", auth=False)
    except RateLimitError as err:
        assert err.retry_after == 0.0
    else:
        raise AssertionError("RateLimitError not raised")

    assert len(api.session.calls) == 3          # 1 attempt + 2 retries


def test_a_connection_error_is_retried_then_raised():
    api = _api([requests.ConnectionError("boom")] * 3)

    try:
        api._request("GET", "https://solar.siseli.com/apis/test", auth=False)
    except NetworkError as err:
        assert err.http_status is None
    else:
        raise AssertionError("NetworkError not raised")

    assert len(api.session.calls) == 3


def test_a_write_is_never_retried():
    api = _api([FakeResponse(502)])

    try:
        api._request(
            "POST",
            "https://solar.siseli.com/apis/remote/device/config/write",
            json_body={"key": "x"},
            retry=False,
            auth=False,
        )
    except NetworkError:
        pass
    else:
        raise AssertionError("NetworkError not raised")

    assert len(api.session.calls) == 1


def test_the_write_path_is_protected_even_when_retry_is_left_on():
    """Defence in depth: the URL alone must keep a write from being re-sent."""
    api = _api([FakeResponse(502)])

    try:
        api._request(
            "POST",
            "https://solar.siseli.com/apis/remote/device/config/write",
            json_body={"key": "x"},
            auth=False,
        )
    except NetworkError:
        pass
    else:
        raise AssertionError("NetworkError not raised")

    assert len(api.session.calls) == 1


def test_the_account_is_masked_in_logs():
    assert _mask_account("lukasz@example.com") == "l***"
    assert _mask_account("") == "?"
    assert _mask_account(None) == "?"
