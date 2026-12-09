"""Exceptions the cloud client raises.

Split from the client so a caller can import the error it handles without
dragging in `requests`: the coordinator needs `AuthenticationError`, the config
flow needs `TokenExpiredError`, and neither wants the transport.
"""
from __future__ import annotations

from typing import Any


class TokenExpiredError(Exception):
    """Raised when the access token has expired and cannot be refreshed.

    The HA integration should catch this and call
    config_entry.async_start_reauth() so the user can re-enter credentials.
    """


class AuthenticationError(Exception):
    """Raised when login credentials are rejected by the server."""


class ApiError(RuntimeError):
    """The API answered ``code != 0``: a real refusal, not a transport fault."""

    def __init__(self, code: Any, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"Siseli API error {code}: {message}")


class NetworkError(RuntimeError):
    """Transport failure: connection, timeout, or an unexpected HTTP status."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        self.http_status = http_status
        super().__init__(message)


class RateLimitError(NetworkError):
    """HTTP 429. ``retry_after`` is what the server asked us to wait, if given."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(message, http_status=429)


class InvalidResponseError(RuntimeError):
    """The body was not JSON, or not the ``{code, message, data}`` shape."""


class EnergyFlowRuleNotConfiguredError(RuntimeError):
    """Raised when the portal returns code 70132 ("Energy flow rule not exists").

    This means the device's *account* has no energy-flow rule configured on
    the portal side — a per-device setup step, not something the client can fix
    by mapping a different field.  Without a distinct error the fallback
    failing this way looked identical to "no data returned", so the device got
    no sensors and no warning either.
    """
