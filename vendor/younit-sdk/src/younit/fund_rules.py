"""EFG Hermes fund rules, derived from each fund's own row in the fund list.

The single source of truth for fund timing and valuation, used by paper trading
and the MCP server's fund value cap. Source: EFG Hermes Mutual Funds Training
Material (Feb 2026), p.8, confirmed to match the API.

- Valuation: "Money Market" funds are BACKWARD (orders use the previous day's
  price); every other fund type is FORWARD (orders use the end-of-day price of
  the order day).
- Order days: ``subscriptionsDays`` / ``redemptionsDays`` from the row.
- Cut-off: ``cutOffTime`` from the row, in Cairo time.
- Currency: ``currencyShortName`` from the row.

Missing or unreadable fields fall back to FORWARD, Sunday to Thursday, 12:00 and
EGP, logged once per fund and field. Public holidays are not handled: a business
day is a weekday on which the fund accepts orders.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Literal
from zoneinfo import ZoneInfo

from younit.logging import get_logger
from younit.models.funds import Fund

_log = get_logger(__name__)

CAIRO_TZ = ZoneInfo("Africa/Cairo")
DEFAULT_CUT_OFF = time(12, 0)
DEFAULT_CURRENCY = "EGP"
BACKWARD_FUND_TYPES = frozenset({"money market"})
# datetime.weekday(): Monday 0 ... Sunday 6. "S" is Sunday, as in the funds' "S-Th".
DAY_CODES: dict[str, int] = {
    "m": 0,
    "t": 1,
    "w": 2,
    "th": 3,
    "f": 4,
    "sa": 5,
    "s": 6,
}
DEFAULT_DAYS = frozenset({6, 0, 1, 2, 3})  # Sunday to Thursday

Side = Literal["subscription", "redemption"]


class Valuation(Enum):
    """Which price an order gets."""

    BACKWARD = "backward"  # the previous day's price, known at order time
    FORWARD = "forward"  # the end-of-day price of the order day, known the next day


@dataclass(frozen=True)
class FundTerms:
    """The rules of one fund, as read from its fund-list row."""

    valuation: Valuation
    subscription_days: frozenset[int]
    redemption_days: frozenset[int]
    cut_off: time
    currency: str

    def days(self, side: Side) -> frozenset[int]:
        return self.redemption_days if side == "redemption" else self.subscription_days


_logged: set[tuple[int | None, str]] = set()
_logged_lock = threading.Lock()


def _log_once(fund: Fund, field: str, fallback: str) -> None:
    key = (fund.fund_id, field)
    with _logged_lock:
        if key in _logged:
            return
        _logged.add(key)
    _log.warning("fund_rule_default", fund_id=fund.fund_id, field=field, fallback=fallback)


def _parse_days(fund: Fund, codes: list[str] | None, field: str) -> frozenset[int]:
    days = {DAY_CODES[c.strip().lower()] for c in codes or [] if c.strip().lower() in DAY_CODES}
    if not days:
        _log_once(fund, field, "Sunday to Thursday")
        return DEFAULT_DAYS
    return frozenset(days)


def rules_for(fund: Fund) -> FundTerms:
    """Read a fund's valuation, order days, cut-off and currency from its row."""
    fund_type = (fund.fund_type or "").strip().lower()
    if not fund_type:
        _log_once(fund, "fundType", "forward")
    valuation = Valuation.BACKWARD if fund_type in BACKWARD_FUND_TYPES else Valuation.FORWARD

    cut_off = fund.cut_off_time.replace(tzinfo=None) if fund.cut_off_time is not None else None
    if cut_off is None:
        _log_once(fund, "cutOffTime", "12:00")
        cut_off = DEFAULT_CUT_OFF

    currency = (fund.currency or "").strip().upper()
    if not currency:
        _log_once(fund, "currencyShortName", DEFAULT_CURRENCY)
        currency = DEFAULT_CURRENCY

    return FundTerms(
        valuation=valuation,
        subscription_days=_parse_days(fund, fund.subscription_days, "subscriptionsDays"),
        redemption_days=_parse_days(fund, fund.redemption_days, "redemptionsDays"),
        cut_off=cut_off,
        currency=currency,
    )


def is_business_day(fund: Fund, day: date, side: Side = "subscription") -> bool:
    """True if the fund accepts ``side`` orders on ``day`` (weekdays only, no holidays)."""
    return day.weekday() in rules_for(fund).days(side)


def next_business_day(fund: Fund, day: date, side: Side = "subscription") -> date:
    """The first business day for ``side`` strictly after ``day``."""
    days = rules_for(fund).days(side)
    candidate = day + timedelta(days=1)
    while candidate.weekday() not in days:  # days is never empty, so this ends within a week
        candidate += timedelta(days=1)
    return candidate


def effective_order_day(fund: Fund, now: datetime, side: Side = "subscription") -> date:
    """The day an order placed at ``now`` counts for.

    Today if today is a business day for ``side`` and ``now`` is before the
    fund's cut-off (Cairo time); otherwise the next business day for ``side``.
    """
    local = now.astimezone(CAIRO_TZ)
    today = local.date()
    terms = rules_for(fund)
    if today.weekday() in terms.days(side) and local.time() < terms.cut_off:
        return today
    return next_business_day(fund, today, side)
