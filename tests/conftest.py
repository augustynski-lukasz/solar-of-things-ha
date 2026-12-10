"""Test configuration for the Solar of Things integration.

Home Assistant's test harness (``pytest-homeassistant-custom-component``) is
optional: the API and catalogue tests are pure Python and must run on a machine
that has neither HA nor the plugin.  When the plugin is missing, the fixtures
below skip themselves, and the modules that need a real ``hass`` fixture skip
through their own ``pytest.importorskip``.
"""
import pytest

try:  # pragma: no cover - depends on the environment, not on the code
    from homeassistant.config_entries import ConfigEntry
    from pytest_homeassistant_custom_component.common import MockConfigEntry
except ImportError:  # offline runner / bare CI
    ConfigEntry = None  # type: ignore[assignment]
    MockConfigEntry = None  # type: ignore[assignment]

from custom_components.solar_of_things.const import DOMAIN

_NEEDS_HARNESS = "pytest-homeassistant-custom-component is not installed"


@pytest.fixture
def mock_config_entry():
    """Return a mock config entry."""
    if MockConfigEntry is None:
        pytest.skip(_NEEDS_HARNESS)
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            "iot_token": "test_token_123",
            "station_id": "123456789012345678",
            "device_id": "876543210987654321",
        },
        entry_id="test_entry_id",
    )


@pytest.fixture
def mock_api_response():
    """Return mock API response data."""
    return {
        "data": {
            "pvInputPower": [{"ts": 1234567890, "value": 2500}],
            "acOutputActivePower": [{"ts": 1234567890, "value": 1800}],
            "batteryDischargeCurrent": [{"ts": 1234567890, "value": 0}],
            "batteryChargingCurrent": [{"ts": 1234567890, "value": 10}],
            "batteryVoltage": [{"ts": 1234567890, "value": 48}],
            "feedInPower": [{"ts": 1234567890, "value": 500}],
            "batterySOC": [{"ts": 1234567890, "value": 75}],
        }
    }
