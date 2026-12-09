"""Tests for the incremental time-series window.

The poll asks only for samples newer than the last one it processed, and uses
the timestamp the API returns to decide whether anything new exists at all.
Those two behaviours decide how much history reaches Home Assistant, so they
are pinned here: the window must follow ``since``, must be clamped so a long
outage cannot turn one poll into a month of rows, and the reported sample time
must come from the payload rather than from the local clock.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from custom_components.solar_of_things.api import SolarOfThingsAPI, _parse_sample_time


def _payload(*stamps: str) -> dict:
    return {
        "code": 0,
        "data": {
            "payload": {
                "timeSeries": list(stamps),
                "fields": {"batteryVoltage": [26.8, 27.1]},
            }
        },
    }


class _StubAPI(SolarOfThingsAPI):
    """API with the HTTP layer replaced by a canned payload.

    "Now" is pinned: the window is clamped against the current time, so a test
    written around a fixed date starts failing once the wall clock moves past
    the clamp on its own.
    """

    NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    def __init__(self, payload: dict) -> None:
        # A token is required by the constructor; _post is stubbed out.
        super().__init__(iot_token="test-token", time_zone="UTC")
        self._stub_payload = payload
        self.requests: list[dict] = []
        self._now = lambda: self.NOW

    def _post(self, path, payload, **kwargs):  # noqa: ANN001 - test double
        self.requests.append(payload)
        return self._stub_payload


def test_parse_sample_time_accepts_zulu_and_offsets():
    zulu = _parse_sample_time("2026-12-08T16:44:41.522Z")
    offset = _parse_sample_time("2026-12-08T17:44:41.522+01:00")

    assert zulu is not None and zulu.tzinfo is not None
    assert offset is not None
    assert zulu == offset
    assert _parse_sample_time("") is None
    assert _parse_sample_time("not-a-date") is None


def test_from_time_follows_the_last_sample():
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))
    since = "2026-12-08T16:40:00.000Z"

    api._fetch_time_series_values("dev", ["batteryVoltage"], since)

    sent = _parse_sample_time(api.requests[0]["fromTime"])
    assert sent is not None
    assert sent == _parse_sample_time(since)


def test_without_since_the_window_stays_one_hour():
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))

    api._fetch_time_series_values("dev", ["batteryVoltage"])

    sent = _parse_sample_time(api.requests[0]["fromTime"])
    to_time = _parse_sample_time(api.requests[0]["toTime"])
    assert sent is not None and to_time is not None
    assert timedelta(hours=1) - timedelta(minutes=1) <= (to_time - sent) <= timedelta(hours=1, minutes=1)


def test_long_outage_is_clamped_to_one_day():
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))
    long_ago = "2026-11-01T00:00:00.000Z"

    api._fetch_time_series_values("dev", ["batteryVoltage"], long_ago)

    sent = _parse_sample_time(api.requests[0]["fromTime"])
    to_time = _parse_sample_time(api.requests[0]["toTime"])
    assert sent is not None and to_time is not None
    assert (to_time - sent) <= timedelta(days=1, minutes=1)


def test_sample_time_comes_from_the_payload():
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))

    assert api.last_sample_time("dev") is None
    api._fetch_time_series_values("dev", ["batteryVoltage"])
    assert api.last_sample_time("dev") == "2026-12-08T16:44:41.522Z"


def test_repeated_sample_is_recognisable():
    """Same timestamp twice means the device produced nothing new."""
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))

    api._fetch_time_series_values("dev", ["batteryVoltage"])
    first = api.last_sample_time("dev")
    api._fetch_time_series_values("dev", ["batteryVoltage"], first)

    assert api.last_sample_time("dev") == first
    # The second request asked from that very sample onwards.  The API time
    # format drops microseconds, so compare to the second.
    second = _parse_sample_time(api.requests[1]["fromTime"])
    assert second is not None
    assert int(second.timestamp()) == int(_parse_sample_time(first).timestamp())


def test_only_the_newest_value_is_published():
    api = _StubAPI(_payload("2026-12-08T16:44:41.522Z"))

    values = api._fetch_time_series_values("dev", ["batteryVoltage"])

    assert values["batteryVoltage"] == 27.1
