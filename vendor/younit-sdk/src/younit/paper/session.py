"""Market session rules for paper trading (EGX, Africa/Cairo)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from younit.logging import get_logger

_log = get_logger(__name__)

CAIRO_TZ = ZoneInfo("Africa/Cairo")
# datetime.weekday(): Monday is 0, Sunday is 6. EGX trades Sunday to Thursday.
TRADING_WEEKDAYS = frozenset({6, 0, 1, 2, 3})
OPEN_TIME = time(10, 0)
CLOSE_TIME = time(14, 30)
STATUS_TIMEOUT_SECONDS = 3.0
STATUS_CACHE = timedelta(minutes=5)
_CLOSED_STATUSES = frozenset({"closed", "trade at last"})
FALLBACK_MESSAGE = "paper session check: market status unavailable, using Sun-Thu 10:00-14:30 Cairo"


def cairo_now() -> datetime:
    """The current time in Africa/Cairo."""
    return datetime.now(CAIRO_TZ)


def is_trading_day(day: date) -> bool:
    """Sunday to Thursday (public holidays are caught by the market status stream)."""
    return day.weekday() in TRADING_WEEKDAYS


class MarketSession:
    """Decides whether the paper market is open.

    Args:
        status_provider: Called with a timeout in seconds; returns the SDK's
            ``market_status()`` string. None uses the clock rules only.
    """

    def __init__(self, status_provider: Callable[[float], str] | None = None) -> None:
        self._status_provider = status_provider
        self._lock = threading.Lock()
        self._cached: tuple[datetime, str] | None = None
        self._fallback_logged = False

    def is_open(self, now: datetime) -> bool:
        """Whether paper orders can trade at ``now``. All session rules live here.

        1. Clock: Sunday to Thursday, 10:00 to 14:30 Cairo. Closed by the clock
           means closed, with no stream call.
        2. Last 15 minutes before the close: no special rule yet (hook below).
        3. Open by the clock: confirm with the market status stream (cached
           5 minutes) to catch holidays. "closed" and "trade at last" mean
           closed; a timeout or unknown status falls back to the clock.
        """
        local = now.astimezone(CAIRO_TZ)
        if not is_trading_day(local.date()) or not OPEN_TIME <= local.time() < CLOSE_TIME:
            return False
        # Hook for the last 15 minutes (14:15 to 14:30); no special rule yet.
        if self._status_provider is None:
            return True
        status = self._status(self._status_provider, local)
        if status in _CLOSED_STATUSES:
            return False
        if status != "open":
            self._log_fallback_once(status)
        return True

    def session_ended(self, day: date, now: datetime) -> bool:
        """Whether the session of ``day`` is over at ``now`` (DAY and GTD expiry)."""
        local = now.astimezone(CAIRO_TZ)
        if local.date() != day:
            return local.date() > day
        if local.time() >= CLOSE_TIME:
            return True
        return local.time() >= OPEN_TIME and not self.is_open(local)

    def _status(self, provider: Callable[[float], str], now: datetime) -> str:
        with self._lock:
            cached = self._cached
            if cached is not None and timedelta(0) <= now - cached[0] < STATUS_CACHE:
                return cached[1]
            try:
                status = provider(STATUS_TIMEOUT_SECONDS)
            except Exception as exc:
                status = f"error: {type(exc).__name__}"
            self._cached = (now, status)
            return status

    def _log_fallback_once(self, status: str) -> None:
        with self._lock:
            if self._fallback_logged:
                return
            self._fallback_logged = True
        _log.warning(FALLBACK_MESSAGE, status=status)
