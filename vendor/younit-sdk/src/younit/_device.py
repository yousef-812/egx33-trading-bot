"""Internal: device enrollment, the signed trading login and per-request signing.

Contract v0.1.0. Phase 1: only the six order endpoints are signed by default.
Server answers are read in the contract style and in EFG's response style
({"data": {...}, "messages": [...]}, camelCase fields).
TOKEN_MODE selects EFG's gateway design (the default) or contract 0.1.0.

Activation ("single" mode): enroll runs the signer's ``activate`` and stores the
activation secret in device.json with status "pending_activation". The next signed
order request carries it, unchanged, in X-Activation; its answer either activates the
device (status "enrolled", secret deleted), keeps it pending, or ends the enrollment.
"""

from __future__ import annotations

import copy
import enum
import json
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from younit import _state
from younit._signer import Signer
from younit.config import Settings
from younit.exceptions import (
    ConfigError,
    DeviceBindingError,
    DeviceNotEnrolled,
    DeviceRejected,
    EnrollmentError,
    EnrollmentExpired,
    EnrollmentRateLimited,
    InvalidCredentials,
    NoSecurityChip,
    SignerError,
    SignerPermissionError,
    TradingAuthError,
)
from younit.http import BearerTokenAuth, raise_for_status
from younit.logging import get_logger

_log = get_logger(__name__)

ENROLL_PATH = "/api/public-keys/devices/enroll"
# Contract proposal (CONTRACT.md section 4); to be confirmed with the server team.
SIGNED_LOGIN_PATH = "/v1/token"
READ_ONLY_LOGIN_PATH = "/api/public-keys/token"
BALANCE_PATH_PREFIX = "/core-services/embedded-trading/balance/"

# Code-only switches; never read from the environment or Settings.
# TOKEN_MODE "single" (EFG gateway, verified on staging 2026-11-06): signed requests carry
# the normal token from READ_ONLY_LOGIN_PATH; there is no signed login and no trading token.
# The activation secret goes on the first signed order request (X-Activation).
# TOKEN_MODE "trading" (contract 0.1.0): signed requests carry a token from SIGNED_LOGIN_PATH;
# the activation secret goes on the signed login.
TOKEN_MODE = "single"  # noqa: S105 - a mode name, not a secret
_ACTIVATION_MODES = {"single": "first_signed_request", "trading": "login"}


class SigningPolicy(enum.Enum):
    """Which API requests carry the trading token and a chip signature."""

    ORDERS_ONLY = "orders_only"
    ALL = "all"


ORDER_ROUTES: tuple[tuple[str, str], ...] = (
    ("POST", "/api/v1/orders/normal"),
    ("PATCH", "/api/v1/orders/normal/{orderId}"),
    ("POST", "/api/v1/orders/normal/{orderId}/cancel"),
    ("POST", "/api/v1/orders/fund"),
    ("PATCH", "/api/v1/orders/fund/{orderId}"),
    ("POST", "/api/v1/orders/fund/{orderId}/cancel"),
)
_ORDER_ROUTE_PATTERNS = tuple(
    (method, re.compile(re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)) + r"\Z"))
    for method, template in ORDER_ROUTES
)
_NEVER_SIGNED_PATHS = frozenset({READ_ONLY_LOGIN_PATH, ENROLL_PATH, SIGNED_LOGIN_PATH})
_REFRESH_CODES = frozenset({"token_expired", "invalid_token"})
_ORDER_REFUSED_MESSAGE = (
    "The server refused this order: this computer must be enrolled to trade. "
    "Call client.enroll_device()."
)
_ENROLLING_NOW_MESSAGE = (
    "This computer is not enrolled for trading. Enrolling now; "
    "Windows will ask for administrator permission once."
)
_ENROLLING_NOW_NO_PROMPT_MESSAGE = (
    "This computer is not enrolled for trading. Enrolling now; "
    "this runs without an administrator prompt."
)
_ACTIVATION_FAILED_MESSAGE = "Activation failed. Please enroll this computer again."
_SAVE_DEFERRED_MESSAGE = (
    "Could not save device state (file in use). It will be saved on the next request."
)
_PENDING = "pending_activation"
_ACTIVE = "enrolled"
_ACTIVATION_FAILED_CODES = ("activation_failed", "enrollment_expired")
_ACTIVATION_CODES = (*_ACTIVATION_FAILED_CODES, "device_revoked", "device_not_enrolled")
# Standard base64 with padding; never base64url.
_SECRET_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")


def _enrolling_now_message() -> str:
    """Only Windows shows an administrator prompt during enrollment."""
    if sys.platform == "win32":
        return _ENROLLING_NOW_MESSAGE
    return _ENROLLING_NOW_NO_PROMPT_MESSAGE


def is_order_route(method: str, path: str) -> bool:
    """True for the six order endpoints (path relative to the API base, no query)."""
    method = method.upper()
    return any(m == method and p.match(path) for m, p in _ORDER_ROUTE_PATTERNS)


def needs_signing(method: str, path: str, policy: SigningPolicy) -> bool:
    """Whether a request (path relative to the API base, no query) must be signed."""
    if policy is SigningPolicy.ALL:
        return path not in _NEVER_SIGNED_PATHS and not path.startswith(BALANCE_PATH_PREFIX)
    return is_order_route(method, path)


_LOGIN_BODY = b"{}"
_MAX_ATTEMPTS_PER_HOUR = 3
_RATE_WINDOW = timedelta(hours=1)
_REFRESH_MARGIN_SECONDS = 30.0
_STATE_FILE = "device.json"
# Windows refuses to replace a file another process (antivirus, indexer) has open.
_RETRY_REPLACE = sys.platform == "win32"
_REPLACE_ATTEMPTS = 10
_os_replace = os.replace
_sleep = time.sleep


def _replace(source: str, target: Path) -> None:
    """os.replace, retried for about 0.7 s on a Windows sharing violation."""
    attempts = _REPLACE_ATTEMPTS if _RETRY_REPLACE else 1
    for attempt in range(1, attempts + 1):
        try:
            _os_replace(source, target)
        except PermissionError:
            if attempt == attempts:
                raise
            _sleep(min(0.02 * attempt, 0.1))
        else:
            return


_NOT_ENROLLED_MESSAGE = (
    "This computer is not enrolled for trading. Call client.enroll_device() to enroll it."
)
_REJECTED_MESSAGE = (
    "This computer cannot be used for trading on this account. Please contact support."
)
_SERVER_NOT_ENROLLED_MESSAGE = (
    "The server does not recognise this computer as enrolled. "
    "Call client.enroll_device() to enroll it again."
)
_CLOCK_HINT = " Check that this computer's clock is set correctly."

_REJECTED_CODES = frozenset(
    {
        "client_has_device",
        "chip_other_client",
        "device_other_client",
        "device_revoked",
    }
)
# Server answers that end the local enrollment.
_UNENROLL_CODES = frozenset({"device_not_enrolled", "device_revoked"})
_TRADING_AUTH_CODES = frozenset(
    {
        "signature_required",
        "body_hash_mismatch",
        "bad_signature",
        "stale_timestamp",
        "replayed_request",
        "invalid_token",
        "token_expired",
        "token_device_mismatch",
        "token_ip_mismatch",
    }
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class TradingToken:
    """A trading token held in memory only."""

    access_token: str = field(repr=False)
    token_type: str
    expires_in: int
    expires_at: float  # time.monotonic() deadline


# Staging wording (EFG response style) as of 2026-11-06, matched case-insensitively.
# To be replaced by codes if the server adds them.
_MESSAGE_CODES: dict[str, str] = {
    "the user already has a device binded": "client_has_device",
    "the device is already enrolled": "chip_other_client",
    "the request signature could not be verified": "bad_signature",
}


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _unwrap(payload: dict[str, Any]) -> dict[str, Any]:
    """EFG style wraps fields in {"data": {...}}; the contract style puts them at the top."""
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _field(fields: dict[str, Any], name: str) -> Any:  # noqa: ANN401
    """Read a snake_case field, or its camelCase spelling."""
    value = fields.get(name)
    if value is None:
        head, *rest = name.split("_")
        value = fields.get(head + "".join(part.title() for part in rest))
    return value


def _first_message(payload: dict[str, Any]) -> str | None:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return None
    return next((m for m in messages if isinstance(m, str) and m.strip()), None)


def _server_error(response: httpx.Response) -> tuple[str | None, str | None]:
    """Return (code, message) from a contract or EFG style error answer."""
    payload = _json_object(response)
    if payload is None:
        return None, None
    fields = _unwrap(payload)
    code = fields.get("error", payload.get("error"))
    if isinstance(code, str):
        message = fields.get("message", payload.get("message"))
        return code, message if isinstance(message, str) and message else None
    text = _first_message(payload)
    if text is None:
        return None, None
    return _MESSAGE_CODES.get(text.strip().lower()), text


def _contract_code(response: httpx.Response) -> str | None:
    return _server_error(response)[0]


def _find_code(response: httpx.Response, codes: tuple[str, ...]) -> str | None:
    """Find one of ``codes`` in an error answer, case-insensitively.

    Looked up in order: "error" at the top level or inside "data" (exact), any
    "messages" string containing the code, then the raw response text.
    """
    payload = _json_object(response)
    if payload is not None:
        for source in (payload, _unwrap(payload)):
            error = source.get("error")
            if isinstance(error, str) and error.strip().lower() in codes:
                return error.strip().lower()
        messages = payload.get("messages")
        texts = (
            [m.lower() for m in messages if isinstance(m, str)]
            if isinstance(messages, list)
            else []
        )
        for code in codes:
            if any(code in text for text in texts):
                return code
    try:
        raw = response.text.lower()
    except (UnicodeDecodeError, httpx.ResponseNotRead):
        return None
    return next((code for code in codes if code in raw), None)


def _is_gateway_block(response: httpx.Response) -> bool:
    """The gateway's HTML block page (see younit.http); the backend never saw the request."""
    return "text/html" in response.headers.get("content-type", "").lower()


def _activation_secret(raw: object) -> str:
    """Remove one trailing newline and check for standard base64; never re-encode."""
    if isinstance(raw, str):
        if raw.endswith("\r\n"):
            raw = raw[:-2]
        elif raw.endswith("\n"):
            raw = raw[:-1]
        if _SECRET_RE.fullmatch(raw) and len(raw) % 4 == 0:
            return raw
    raise SignerError("The signer returned an invalid activation secret.", code="bad_output")


def _raise_server_error(response: httpx.Response) -> None:
    """Raise the exception for a contract error answer; fall back to the HTTP mapping."""
    code, message = _server_error(response)
    if code is None:
        # raise_for_status puts the server's "messages" text in the exception message.
        raise_for_status(response)
        detail = f": {message}" if message else ""
        raise DeviceBindingError(f"Unexpected HTTP {response.status_code} from the server{detail}.")
    message = message or code

    if code == "too_many_enrollments":
        raise EnrollmentRateLimited(message, code=code)
    if code == "enrollment_expired":
        raise EnrollmentExpired(message, code=code)
    if code in ("activation_failed", "attestation_rejected"):
        raise EnrollmentError(message, code=code)
    if code == "device_not_enrolled":
        raise DeviceNotEnrolled(
            _SERVER_NOT_ENROLLED_MESSAGE,
            code=code,
            status_code=response.status_code,
            response_body=response.text,
        )
    if code in _REJECTED_CODES:
        raise DeviceRejected(f"{_REJECTED_MESSAGE} ({message})", code=code)
    if code == "invalid_api_key":
        raise InvalidCredentials(message, code=code, status_code=response.status_code)
    if code in _TRADING_AUTH_CODES:
        hint = _CLOCK_HINT if code == "stale_timestamp" else ""
        raise TradingAuthError(f"{message}{hint}", code=code)
    raise_for_status(response)
    raise DeviceBindingError(message, code=code)


_ALREADY_ENROLLED_STATUSES = frozenset({"already_enrolled", "enrolled", "success"})


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _parse_enroll_answer(response: httpx.Response) -> dict[str, Any]:
    """Normalise a contract or EFG style enroll answer to the contract field names.

    The fields decide the flow, not the status word: staging answers a challenge
    with status "success", the contract with "challenge". Staging answers a device
    that is already active with status "success", an empty challenge and an
    enrollmentId; that is already enrolled.
    """
    payload = _json_object(response)
    if payload is None:
        raise EnrollmentError("Unexpected enrollment answer.", code="bad_response")
    fields = _unwrap(payload)
    status = _field(fields, "status")
    device_id = _field(fields, "device_id")
    enrollment_id = _field(fields, "enrollment_id")
    challenge = _field(fields, "challenge")
    already = isinstance(status, str) and status.lower() in _ALREADY_ENROLLED_STATUSES
    no_challenge = challenge is None or challenge == ""

    if _is_text(challenge) and _is_text(enrollment_id):
        if _is_text(device_id):
            return {
                "status": "challenge",
                "device_id": device_id,
                "enrollment_id": enrollment_id,
                "challenge": challenge,
            }
    elif already and no_challenge and _is_text(device_id):
        return {"status": "already_enrolled", "device_id": device_id}

    partial = already or _is_text(challenge) or _is_text(enrollment_id)
    problem = "Incomplete" if partial else "Unexpected"
    shown = repr(status)
    if len(shown) > 80:
        shown = shown[:77] + "..."
    raise EnrollmentError(f"{problem} enrollment answer: status {shown}.", code="bad_response")


class DeviceBinding:
    """Enrollment, the local device state and the signed trading login."""

    def __init__(
        self,
        *,
        http: httpx.Client,
        base_url: str,
        default_headers: dict[str, str],
        settings: Settings,
        signer: Callable[[], Signer],
        now: Callable[[], datetime] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._default_headers = default_headers
        self._settings = settings
        self._signer = signer
        self._now = now if now is not None else _utcnow
        self._clock = clock if clock is not None else time.monotonic
        if TOKEN_MODE not in _ACTIVATION_MODES:
            raise ConfigError(f"Unsupported device binding mode: TOKEN_MODE={TOKEN_MODE!r}.")
        self.token_mode = TOKEN_MODE
        self.activation_mode = _ACTIVATION_MODES[TOKEN_MODE]
        # Held by the one order request that carries X-Activation, until its answer is handled.
        self.activation_lock = threading.Lock()
        # State whose save after a server answer failed; it wins over device.json.
        self._unsaved: dict[str, Any] | None = None
        self._state_lock = threading.RLock()

    def pending_activation(self) -> str | None:
        """The stored activation secret while the device is pending activation."""
        entry = self._entry()
        secret = entry.get("activation_secret")
        if entry.get("status") == _PENDING and isinstance(secret, str) and secret:
            return secret
        return None

    def activation_accepted(self, secret: str) -> None:
        """Mark the device active and delete the secret it was activated with."""
        if self.pending_activation() == secret:
            self._update_entry(status=_ACTIVE, activation_secret=None, after_response=True)
            _log.info("device_activated")

    def activation_refused(self, secret: str) -> bool:
        """End the pending enrollment; False if the state no longer holds ``secret``."""
        if self.pending_activation() != secret:
            return False
        self._update_entry(status=None, activation_secret=None, after_response=True)
        return True

    # ------------------------------------------------------------------
    # Local state (device.json)
    # ------------------------------------------------------------------

    @staticmethod
    def _state_path() -> Path:
        return _state.state_dir() / _STATE_FILE

    def _load_all(self) -> dict[str, Any]:
        if self._unsaved is not None:
            # A save after a server answer failed: this process's state wins over the file.
            return copy.deepcopy(self._unsaved)
        path = self._state_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            _log.warning("device_state_unreadable")
            return {}
        return data if isinstance(data, dict) else {}

    def _write_all(self, data: dict[str, Any]) -> None:
        path = self._state_path()
        # mkstemp creates the file owner-only (0600) on POSIX and os.replace keeps the mode;
        # on Windows it inherits the per-user %LOCALAPPDATA% ACL.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".device-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
            _replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._unsaved = None

    def _save_all(self, data: dict[str, Any], *, after_response: bool = False) -> None:
        """Write device.json; after a server answer, a failed write never raises.

        The server already accepted or refused that request, so raising would make the
        caller think it failed. The state is kept in memory and written on the next request.
        """
        if not after_response:
            self._write_all(data)
            return
        try:
            self._write_all(data)
        except OSError:
            self._unsaved = copy.deepcopy(data)
            _log.warning(_SAVE_DEFERRED_MESSAGE)

    def flush_unsaved(self) -> None:
        """Retry writing state kept in memory after a failed save (no-op otherwise)."""
        if self._unsaved is None:
            return
        with self._state_lock:
            if self._unsaved is None:
                return
            try:
                self._write_all(self._unsaved)
            except OSError:
                return

    def _entry(self) -> dict[str, Any]:
        entry = self._load_all().get(self._settings.trading_id)
        return dict(entry) if isinstance(entry, dict) else {}

    def _update_entry(self, *, after_response: bool = False, **changes: Any) -> None:  # noqa: ANN401
        with self._state_lock:
            data = self._load_all()
            entry = data.get(self._settings.trading_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            for key, value in changes.items():
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
            data[self._settings.trading_id] = entry
            self._save_all(data, after_response=after_response)

    def is_enrolled(self) -> bool:
        """True when enrolled, including while activation is pending."""
        return self._entry().get("status") in (_ACTIVE, _PENDING)

    def is_active(self) -> bool:
        return self._entry().get("status") == _ACTIVE

    def clock(self) -> float:
        return self._clock()

    def local_status(self) -> dict[str, Any]:
        """The device.json entry for this trading ID (no server call), without the secret."""
        entry = self._entry()
        entry.pop("activation_secret", None)
        entry.setdefault("status", "not_enrolled")
        entry.setdefault("attempts", [])
        return entry

    def _clear_enrolled(self) -> None:
        """Called after a server refusal, so a failed save never raises."""
        if self.is_enrolled():
            self._update_entry(status=None, activation_secret=None, after_response=True)

    # ------------------------------------------------------------------
    # Rate limit
    # ------------------------------------------------------------------

    def _recent_attempts(self) -> list[datetime]:
        cutoff = self._now() - _RATE_WINDOW
        recent = []
        for raw in self._entry().get("attempts", []):
            try:
                at = datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                continue
            if at > cutoff:
                recent.append(at)
        return sorted(recent)

    def _retry_after(self) -> float | None:
        """Seconds until the next attempt is allowed, or None if allowed now."""
        recent = self._recent_attempts()
        if len(recent) < _MAX_ATTEMPTS_PER_HOUR:
            return None
        wait = recent[-_MAX_ATTEMPTS_PER_HOUR] + _RATE_WINDOW - self._now()
        return max(wait.total_seconds(), 0.0)

    def _check_rate(self) -> None:
        retry_after = self._retry_after()
        if retry_after is not None:
            minutes = max(1, round(retry_after / 60))
            raise EnrollmentRateLimited(
                "Too many enrollment attempts in the last hour. "
                f"Try again in about {minutes} minute(s).",
                code="too_many_enrollments",
                retry_after=retry_after,
            )

    def _record_attempt(self) -> str:
        stamp = self._now().isoformat()
        attempts = [at.isoformat() for at in self._recent_attempts()] + [stamp]
        self._update_entry(attempts=attempts)
        return stamp

    def _forget_attempt(self, stamp: str) -> None:
        attempts = [a for a in self._entry().get("attempts", []) if a != stamp]
        self._update_entry(attempts=attempts)

    # ------------------------------------------------------------------
    # Server calls
    # ------------------------------------------------------------------

    def _api_key(self) -> str:
        return self._settings.api_key.get_secret_value()

    def _post_enroll(self, key: dict[str, Any]) -> dict[str, Any]:
        body = {
            "public_jwk": key.get("public_jwk"),
            "device_name": key.get("device_name"),
            "platform": key.get("platform"),
            "attestation": key.get("attestation"),
        }
        headers = {
            **self._default_headers,
            "X-API-Key": self._api_key(),
            "Content-Type": "application/json",
        }
        response = self._http.post(
            f"{self._base_url}{ENROLL_PATH}",
            content=json.dumps(body, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            auth=httpx.Auth(),  # The read-only bearer token must not be sent here.
            follow_redirects=False,
        )
        if not response.is_success:
            _raise_server_error(response)
        raise_for_status(response)
        return _parse_enroll_answer(response)

    def _login_target(self) -> str:
        return urlsplit(self._base_url).path.rstrip("/") + SIGNED_LOGIN_PATH

    def login(
        self, *, enrollment_id: str | None = None, activation: str | None = None
    ) -> TradingToken:
        """Signed login; the enrollment headers are sent only on the first login."""
        signature = self._signer().sign_request("POST", self._login_target(), _LOGIN_BODY)
        headers = {
            **self._default_headers,
            "Content-Type": "application/json",
            "X-API-Key": self._api_key(),
            **signature,
        }
        if enrollment_id is not None and activation is not None:
            headers["X-Enrollment-Id"] = enrollment_id
            headers["X-Activation"] = activation
        response = self._http.post(
            f"{self._base_url}{SIGNED_LOGIN_PATH}",
            content=_LOGIN_BODY,
            headers=headers,
            auth=httpx.Auth(),  # Trading login uses X-API-Key, not the read-only token.
            follow_redirects=False,
        )
        if not response.is_success:
            try:
                _raise_server_error(response)
            except (DeviceRejected, DeviceNotEnrolled) as exc:
                if exc.code in _UNENROLL_CODES:
                    self._clear_enrolled()
                raise
        raise_for_status(response)
        return self._parse_token(response)

    def _parse_token(self, response: httpx.Response) -> TradingToken:
        payload = _json_object(response)
        if payload is None:
            raise TradingAuthError("The login answer was not a JSON object.", code="bad_response")
        fields = _unwrap(payload)
        token = _field(fields, "access_token")
        token_type = _field(fields, "token_type")
        expires_in = _field(fields, "expires_in")
        if (
            not isinstance(token, str)
            or not token
            or not isinstance(token_type, str)
            or not token_type
            or type(expires_in) is not int
            or expires_in <= 0
        ):
            raise TradingAuthError("The login answer is missing token fields.", code="bad_response")
        return TradingToken(token, token_type, expires_in, self._clock() + expires_in)

    # ------------------------------------------------------------------
    # Enrollment
    # ------------------------------------------------------------------

    def _require_chip(self, status: dict[str, Any]) -> None:
        chip = status.get("chip")
        if chip == "present":
            return
        if chip == "not_found":
            raise NoSecurityChip("No security chip (TPM) was found on this computer.", code=chip)
        if chip == "no_permission":
            raise SignerPermissionError("No permission to use the security chip.", code=chip)
        raise SignerError(
            str(status.get("message") or "The security chip is not usable."),
            code=str(chip or "unknown"),
        )

    def enroll(self) -> tuple[dict[str, Any], TradingToken | None]:
        """Enroll this computer; returns ({device_id, status}, trading token or None).

        TOKEN_MODE "single": a challenge answer runs ``activate`` and leaves the device
        "pending_activation" with the secret stored for the next signed order request.
        TOKEN_MODE "trading" logs in and returns the trading token; "single" returns None.
        """
        signer = self._signer()
        self._require_chip(signer.status())
        # Without --new the signer reuses an existing key and returns its proof.
        key = signer.register()

        for attempt in range(2):
            self._check_rate()
            stamp = self._record_attempt()
            _log.info("device_enrollment_request")
            answer = self._post_enroll(key)
            device_id = answer["device_id"]

            if answer["status"] == "already_enrolled":
                # Contract rule 7: an already_enrolled answer does not count as an attempt.
                self._forget_attempt(stamp)
                self._update_entry(device_id=device_id, status=_ACTIVE, activation_secret=None)
                token = self.login() if self.token_mode == "trading" else None  # noqa: S105
                _log.info("device_already_enrolled")
                return {"device_id": device_id, "status": "enrolled"}, token

            if self.activation_mode == "first_signed_request":
                secret = _activation_secret(signer.activate(answer["challenge"]))
                self._update_entry(
                    device_id=device_id,
                    status=_PENDING,
                    enrolled_at=self._now().isoformat(),
                    activation_secret=secret,
                )
                _log.info("device_activation_pending")
                return {"device_id": device_id, "status": _PENDING}, None

            activation = signer.activate(answer["challenge"])
            try:
                token = self.login(enrollment_id=answer["enrollment_id"], activation=activation)
            except EnrollmentExpired:
                if attempt == 0 and self._retry_after() is None:
                    _log.warning(
                        "device_enrollment_expired_restarting",
                        reason="the administrator prompt took more than 5 minutes",
                    )
                    continue
                raise
            self._update_entry(
                device_id=device_id, status=_ACTIVE, enrolled_at=self._now().isoformat()
            )
            _log.info("device_enrolled")
            return {"device_id": device_id, "status": "enrolled"}, token

        raise EnrollmentExpired("The enrollment expired twice.", code="enrollment_expired")


class TradingSession:
    """Holds the trading token in memory and logs in again before it expires."""

    def __init__(self, binding: DeviceBinding) -> None:
        self._binding = binding
        self._token: TradingToken | None = None

    def set_token(self, token: TradingToken) -> None:
        self._token = token

    def invalidate(self) -> None:
        """Drop the cached token so the next call logs in again."""
        self._token = None

    def get_authorization(self) -> str:
        """Return the Authorization header value for the trading token."""
        token = self._valid_token()
        return f"{token.token_type} {token.access_token}"

    def get_token(self) -> str:
        """Return a valid trading token, logging in when under 30 s remain."""
        return self._valid_token().access_token

    def _valid_token(self) -> TradingToken:
        if not self._binding.is_enrolled():
            self._token = None
            raise DeviceNotEnrolled(_NOT_ENROLLED_MESSAGE, code="not_enrolled")
        token = self._token
        if token is None or token.expires_at - self._binding.clock() < _REFRESH_MARGIN_SECONDS:
            try:
                token = self._binding.login()
            except (DeviceRejected, DeviceNotEnrolled):
                self._token = None
                raise
            self._token = token
        return token


class TradingAuth(httpx.Auth):
    """Sign one request with the chip and attach the token for TOKEN_MODE.

    "single": the normal Authorization value (same as BearerTokenAuth).
    "trading": the token from the signed login (TradingSession).
    """

    requires_request_body = True
    requires_response_body = True

    def __init__(
        self,
        *,
        session: TradingSession,
        binding: DeviceBinding,
        signer: Callable[[], Signer],
        enroll: Callable[[], object],
        base_path: str,
        authorization: Callable[[], str],
        refresh_authorization: Callable[[], str],
    ) -> None:
        self._session = session
        self._binding = binding
        self._signer = signer
        self._enroll = enroll
        self._base_path = base_path
        self._normal_authorization = authorization
        self._refresh_normal_authorization = refresh_authorization

    def _single(self) -> bool:
        return self._binding.token_mode == "single"  # noqa: S105

    def flush_unsaved_state(self) -> None:
        """Retry a device state save that failed after an earlier server answer."""
        self._binding.flush_unsaved()

    def _authorization(self) -> str:
        if not self._binding.is_enrolled():
            _log.info(_enrolling_now_message())
            self._enroll()
        if self._single():
            return self._normal_authorization()
        return self._session.get_authorization()

    def _begin(self) -> tuple[str, str | None]:
        """Return (authorization, activation secret or None).

        With a secret, the activation lock is held and the caller must release it once the
        answer is handled; requests that wait here then re-read the state.
        """
        lock = self._binding.activation_lock
        held = False
        try:
            if self._binding.pending_activation() is not None:
                lock.acquire()
                held = True
            authorization = self._authorization()
            if not held and self._binding.pending_activation() is not None:
                lock.acquire()
                held = True
                authorization = self._authorization()
            secret = self._binding.pending_activation() if held else None
        except BaseException:
            if held:
                lock.release()
            raise
        if held and secret is None:
            lock.release()
        return authorization, secret

    def _refreshed_authorization(self) -> str:
        if self._single():
            return self._refresh_normal_authorization()
        self._session.invalidate()
        return self._authorization()

    def _is_token_problem(self, response: httpx.Response) -> bool:
        """A 401 about the token, not a signature refusal (those are never retried)."""
        if response.status_code != 401:
            return False
        code = _contract_code(response)
        if code in _REFRESH_CODES:
            return True
        # EFG answers an expired normal token without a contract code.
        return self._single() and code is None

    def _sign(self, request: httpx.Request, authorization: str) -> None:
        # Sign the exact target and bytes that go on the wire.
        target = request.url.raw_path.decode("ascii")
        headers = self._signer().sign_request(request.method, target, request.content)
        request.headers["Authorization"] = authorization
        request.headers.update(headers)

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        authorization, secret = self._begin()
        if secret is None:
            response = yield from self._send(request, authorization)
            self._raise_for_refusal(request, response)
            return
        try:
            request.headers["X-Activation"] = secret
            response = yield from self._send(request, authorization)
            self._settle_activation(request, response, secret)
        finally:
            self._binding.activation_lock.release()

    def _send(
        self, request: httpx.Request, authorization: str
    ) -> Generator[httpx.Request, httpx.Response, httpx.Response]:
        self._sign(request, authorization)
        response = yield request
        if self._is_token_problem(response):
            self._sign(request, self._refreshed_authorization())
            response = yield request
        return response

    def _settle_activation(
        self, request: httpx.Request, response: httpx.Response, secret: str
    ) -> None:
        """Apply the activation request's answer to the local state, then raise as usual."""
        status = response.status_code
        code = None if response.is_success else _find_code(response, _ACTIVATION_CODES)
        if status == 400 and code in _ACTIVATION_FAILED_CODES:
            # Another request may have activated the device meanwhile; keep that enrollment.
            if self._binding.is_active() or not self._binding.activation_refused(secret):
                raise_for_status(response)
            self._session.invalidate()
            _log.warning("device_activation_failed", code=code)
            raise EnrollmentError(_ACTIVATION_FAILED_MESSAGE, code=code)
        if code in _UNENROLL_CODES:
            self._binding.activation_refused(secret)
            self._session.invalidate()
        elif response.is_success:
            if _is_gateway_block(response):
                raise_for_status(response)
            self._binding.activation_accepted(secret)
        elif 400 <= status < 500 and status not in (401, 403, 429):
            self._binding.activation_accepted(secret)
        self._raise_for_refusal(response.request, response)

    def _raise_for_refusal(self, request: httpx.Request, response: httpx.Response) -> None:
        if response.is_success:
            return
        code, text = _server_error(response)
        if code is not None:
            if code in _UNENROLL_CODES:
                self._binding._clear_enrolled()
                self._session.invalidate()
            _raise_server_error(response)
        path = _relative_path(request, self._base_path)
        # Phase 1 placeholder: exact server answers are to be confirmed on staging.
        if response.status_code in (401, 403) and is_order_route(request.method, path):
            message = _ORDER_REFUSED_MESSAGE
            if text is not None:
                message = f"{message} Server message: {text}"
            raise DeviceNotEnrolled(
                message,
                code="order_refused",
                status_code=response.status_code,
                response_body=response.text,
            )


def _relative_path(request: httpx.Request, base_path: str) -> str:
    path = request.url.path
    if base_path and path.startswith(base_path):
        path = path[len(base_path) :] or "/"
    return path


class RequestAuth(httpx.Auth):
    """Route each request to the trading signature or the read-only token."""

    requires_request_body = True
    requires_response_body = True

    def __init__(
        self,
        *,
        read_only: BearerTokenAuth,
        trading: TradingAuth,
        policy: SigningPolicy,
        api_base_url: str,
    ) -> None:
        parts = urlsplit(api_base_url)
        self._read_only = read_only
        self._trading = trading
        self._policy = policy
        self._api_netloc = parts.netloc.lower()
        self._base_path = parts.path.rstrip("/")

    def _needs_signing(self, request: httpx.Request) -> bool:
        if request.url.netloc.decode("ascii").lower() != self._api_netloc:
            return False
        return needs_signing(request.method, _relative_path(request, self._base_path), self._policy)

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        self._trading.flush_unsaved_state()
        if self._needs_signing(request):
            yield from self._trading.auth_flow(request)
        else:
            yield from self._read_only.auth_flow(request)
