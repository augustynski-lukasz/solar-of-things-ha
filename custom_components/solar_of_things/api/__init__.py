"""The cloud API, independent of Home Assistant.

Everything in here describes the vendor's API — transport, endpoints, error
codes, the attribute catalogue and the data tables — and imports nothing from
`homeassistant`.  The integration above it (config flow, coordinators, entity
platforms) consumes this package; nothing here knows the integration exists.

Layout:

``client``     `SolarOfThingsAPI`: login, refresh, retry policy, parsing
``errors``     the exception tree, so callers can handle one error type
``const``      endpoints, credentials, reading tables, catalogue policy
``catalogue``  catalogue → entity specifications (`classify`, `build_specs`)
"""
from __future__ import annotations

from .catalogue import (
    PLATFORM_NUMBER,
    PLATFORM_SELECT,
    PLATFORM_SENSOR,
    PLATFORM_SWITCH,
    PLATFORM_TEXT,
    Attribute,
    Catalogue,
    EntitySpec,
    build_specs,
    classify,
    derived_specs,
    detect_voltage_family,
    merge_sticky,
    parse_catalogue,
    station_specs,
)
from .parsing import (
    has_realtime_values,
    map_energy_flow_fields,
    missing_realtime_keys,
    parse_monthly_summary,
    split_pv_strings,
    sum_real_points,
)
from .client import (
    SolarOfThingsAPI,
    _mask_account,
    _parse_sample_time,
    resolve_setting_key,
)
from .errors import (
    ApiError,
    AuthenticationError,
    EnergyFlowRuleNotConfiguredError,
    InvalidResponseError,
    NetworkError,
    RateLimitError,
    TokenExpiredError,
)

__all__ = [
    "ApiError",
    "Attribute",
    "AuthenticationError",
    "Catalogue",
    "EnergyFlowRuleNotConfiguredError",
    "EntitySpec",
    "InvalidResponseError",
    "NetworkError",
    "PLATFORM_NUMBER",
    "PLATFORM_SELECT",
    "PLATFORM_SENSOR",
    "PLATFORM_SWITCH",
    "PLATFORM_TEXT",
    "RateLimitError",
    "SolarOfThingsAPI",
    "TokenExpiredError",
    "build_specs",
    "has_realtime_values",
    "map_energy_flow_fields",
    "missing_realtime_keys",
    "parse_monthly_summary",
    "split_pv_strings",
    "sum_real_points",
    "classify",
    "derived_specs",
    "detect_voltage_family",
    "merge_sticky",
    "parse_catalogue",
    "resolve_setting_key",
    "station_specs",
]
