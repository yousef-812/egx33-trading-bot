"""Exception hierarchy for the EFG API Python SDK.

All exceptions raised by this SDK are subclasses of :class:`EFGError`.

Hierarchy::

    EFGError
    ├── AuthError
    │   ├── InvalidCredentials
    │   └── TokenExpired
    ├── APIError                 # HTTP 4xx / 5xx
    │   ├── BadRequest           # 400
    │   ├── Unauthorized         # 401 (after refresh attempt)
    │   ├── Forbidden            # 403
    │   ├── NotFound             # 404
    │   ├── RateLimited          # 429
    │   └── ServerError          # 5xx
    ├── OrderError
    │   ├── OrderRejected
    │   ├── InsufficientFunds
    │   └── InvalidOrder
    ├── InvalidSymbol
    │   └── AmbiguousSymbol      # listed in several markets; pass market_id
    ├── ConfigError
    └── DeviceBindingError
        ├── SignerUnavailable
        ├── NoSecurityChip         # signer exit 3
        ├── SignerPermissionError  # signer exit 4
        ├── DeviceNotRegistered    # signer exit 5
        ├── ElevationDeclined
        ├── SignerError            # any other signer failure
        ├── DeviceNotEnrolled      # no local enrollment for trading
        ├── EnrollmentRateLimited  # too_many_enrollments
        ├── EnrollmentExpired      # enrollment_expired
        ├── EnrollmentError        # activation_failed, attestation_rejected; also
        │                          # enrollment_expired on the first signed order
        ├── DeviceRejected         # device refused for this account
        └── TradingAuthError       # signed request or trading token refused
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


class EFGError(Exception):
    """Base exception for all errors raised by the EFG API SDK."""

    def __init__(self, message: str, **kwargs: Any) -> None:  # noqa: ANN401
        super().__init__(message)
        self.message = message
        # Attach any additional context attributes
        for key, value in kwargs.items():
            setattr(self, key, value)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.message!r})"


# ---------------------------------------------------------------------------
# Auth errors
# ---------------------------------------------------------------------------


class AuthError(EFGError):
    """Authentication or authorisation failure."""


class InvalidCredentials(AuthError):  # noqa: N818
    """TRADING_ID or API_KEY was rejected by the token endpoint."""


class TokenExpired(AuthError):  # noqa: N818
    """A token expired and could not be refreshed automatically."""


# ---------------------------------------------------------------------------
# API errors (HTTP)
# ---------------------------------------------------------------------------


class APIError(EFGError):
    """An HTTP error response was returned by the API.

    Attributes:
        status_code: The HTTP status code.
        response_body: The raw response body string (may be empty).
        request_id: The ``X-Request-Id`` header value, if present.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        response_body: str = "",
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body
        self.request_id = request_id

    def __repr__(self) -> str:
        return f"{type(self).__name__}(status_code={self.status_code}, message={self.message!r})"


class BadRequest(APIError):  # noqa: N818
    """HTTP 400 — the request was malformed or rejected by the server."""


class Unauthorized(APIError):  # noqa: N818
    """HTTP 401 — authentication failed even after a token refresh attempt."""


class Forbidden(APIError):  # noqa: N818
    """HTTP 403 — authenticated but not authorised for this resource."""


class NotFound(APIError):  # noqa: N818
    """HTTP 404 — the requested resource does not exist."""


class RateLimited(APIError):  # noqa: N818
    """HTTP 429 — too many requests; back off and retry later."""


class ServerError(APIError):
    """HTTP 5xx — the backend returned a server error."""


# ---------------------------------------------------------------------------
# Order errors
# ---------------------------------------------------------------------------


class OrderError(EFGError):
    """Business-logic failure related to order placement or management."""


class OrderRejected(OrderError):  # noqa: N818
    """The exchange or broker rejected the order."""


class InsufficientFunds(OrderError):  # noqa: N818
    """Not enough buying power to place this order."""


class InvalidOrder(OrderError):  # noqa: N818
    """The order parameters are invalid (e.g. price out of allowed range)."""


# ---------------------------------------------------------------------------
# Symbol / config errors
# ---------------------------------------------------------------------------


class InvalidSymbol(EFGError):  # noqa: N818
    """The ticker symbol is not found in the symbol map for the searched markets.

    Attributes:
        symbol: The ticker string that was not found.
        market_id: The first market that was searched (kept for compatibility).
        market_ids: Every market that was searched.
        failed_markets: Markets that failed to load, mapped to the error text.
    """

    def __init__(
        self,
        symbol: str,
        market_id: int = 1,
        *,
        market_ids: Sequence[int] | None = None,
        failed_markets: Mapping[int, str] | None = None,
    ) -> None:
        searched = tuple(market_ids) if market_ids else (market_id,)
        failed = dict(failed_markets or {})
        noun = "market" if len(searched) == 1 else "markets"
        message = f"Symbol {symbol!r} not found in {noun} {_market_list(searched)}."
        if failed:
            message += (
                f" Market {_market_list(tuple(failed))} failed to load "
                f"({'; '.join(failed.values())}); "
                "call client.refresh_symbols() to retry it."
            )
        else:
            message += (
                " Call client.refresh_symbols() to rebuild the cache, "
                "or verify the ticker is listed."
            )
        super().__init__(message)
        self.symbol = symbol
        self.market_id = searched[0]
        self.market_ids = searched
        self.failed_markets = failed


class AmbiguousSymbol(InvalidSymbol):
    """The ticker symbol is listed in more than one market; pass ``market_id``.

    Subclass of :class:`InvalidSymbol`, so existing ``except InvalidSymbol``
    handlers still catch it.

    Attributes:
        symbol: The ticker string.
        market_ids: The markets the symbol is listed in.
    """

    def __init__(self, symbol: str, market_ids: Sequence[int]) -> None:
        found = tuple(market_ids)
        EFGError.__init__(
            self,
            f"Symbol {symbol!r} is listed in markets {_market_list(found)}; "
            "pass market_id= to choose one.",
        )
        self.symbol = symbol
        self.market_id = found[0]
        self.market_ids = found
        self.failed_markets = {}


def _market_list(market_ids: Sequence[int]) -> str:
    from younit.enums import MARKET_NAMES

    return ", ".join(
        f"{mid} ({MARKET_NAMES[mid]})" if mid in MARKET_NAMES else str(mid) for mid in market_ids
    )


class ConfigError(EFGError):
    """Required configuration is missing or invalid."""


# ---------------------------------------------------------------------------
# Device binding errors (younit-signer)
# ---------------------------------------------------------------------------


class DeviceBindingError(EFGError):
    """Base class for device binding failures reported by or about the signer.

    Attributes:
        code: The signer's error code, if it reported one.
        exit_code: The signer's exit code, if it ran.
    """

    def __init__(
        self, message: str, *, code: str | None = None, exit_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


class SignerUnavailable(DeviceBindingError):  # noqa: N818
    """The signer executable is missing, or this platform is not supported yet."""


class NoSecurityChip(DeviceBindingError):  # noqa: N818
    """No TPM security chip was found on this device (signer exit 3)."""


class SignerPermissionError(DeviceBindingError):
    """No permission to use the security chip (signer exit 4)."""


class DeviceNotRegistered(DeviceBindingError):  # noqa: N818
    """This device has no signing key yet (signer exit 5)."""


class ElevationDeclined(DeviceBindingError):  # noqa: N818
    """The user declined the Windows administrator prompt."""


class SignerError(DeviceBindingError):
    """Any other signer failure: internal error, bad output or timeout."""


class DeviceNotEnrolled(DeviceBindingError):  # noqa: N818
    """This computer is not enrolled for trading yet.

    Attributes:
        status_code: The HTTP status, when the server refused an order.
        response_body: The raw response body, when the server refused an order.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        exit_code: int | None = None,
        status_code: int | None = None,
        response_body: str = "",
    ) -> None:
        super().__init__(message, code=code, exit_code=exit_code)
        self.status_code = status_code
        self.response_body = response_body


class EnrollmentRateLimited(DeviceBindingError):  # noqa: N818
    """Too many enrollment attempts in the last hour.

    Attributes:
        retry_after: Seconds until the next attempt is allowed, if known.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        exit_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, code=code, exit_code=exit_code)
        self.retry_after = retry_after


class EnrollmentExpired(DeviceBindingError):  # noqa: N818
    """The enrollment in progress expired or is unknown to the server."""


class EnrollmentError(DeviceBindingError):
    """The server refused the chip proof or the chip's answer.

    Also raised when the first signed order request is refused with
    ``activation_failed`` or ``enrollment_expired``; enroll this computer again.
    """


class DeviceRejected(DeviceBindingError):  # noqa: N818
    """The server refuses this computer for this account."""


class TradingAuthError(DeviceBindingError):
    """A signed request or the trading token was refused."""


# ---------------------------------------------------------------------------
# Streaming errors
# ---------------------------------------------------------------------------


class StreamingError(EFGError):
    """Base class for real-time Lightstreamer streaming errors."""


class ConnectionFailed(StreamingError):  # noqa: N818
    """The Lightstreamer connection could not be established or was lost.

    Attributes:
        status: The Lightstreamer status string at the time of failure.
    """

    def __init__(self, message: str, *, status: str = "") -> None:
        super().__init__(message)
        self.status = status


class SubscriptionFailed(StreamingError):  # noqa: N818
    """A Lightstreamer subscription was rejected by the server.

    Attributes:
        code: The Lightstreamer error code.
        error_message: The error message from the server.
    """

    def __init__(self, message: str, *, code: int = 0, error_message: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.error_message = error_message
