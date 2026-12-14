"""Fund order bookkeeping for paper trading.

Fund facts (valuation, order days, cut-off, currency) come only from
:mod:`younit.fund_rules`. This module adds the paper account's bookkeeping.

- When an order fills (:func:`fill_plan`):
  - BACKWARD fund (Money Market), placed before the cut-off on a business day:
    fills at once at the current fund-list price.
  - BACKWARD fund otherwise: fills on the effective order day, at the fund-list
    price then.
  - FORWARD fund: fills on the first call on the business day after the
    effective order day, at the fund-list price then (that day's end-of-day NAV).
- Only EGP funds are supported.
- Subscription: cash is reserved at placement (quantity x order price + fees).
  At execution the order buys the largest whole number of units, up to the
  units asked for, that the reserved cash covers after fees. The rest is
  released. Zero units means the order is rejected and everything released.
- Redemption: the units are reserved at placement; at execution the account
  receives units x price minus fees.
- Fees: :meth:`FundRules.fee`, 0 by default, configured separately from stock fees.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime

from younit.fund_rules import (
    CAIRO_TZ,
    Side,
    Valuation,
    effective_order_day,
    next_business_day,
    rules_for,
)
from younit.models.funds import Fund

_EPSILON = 1e-9
REJECTED_PRICE_REASON = "Fund price rose above the reserved cash."
NON_EGP_MESSAGE = "USD funds are not supported in paper trading yet."


def fill_plan(fund: Fund, now: datetime, side: Side) -> tuple[date, bool]:
    """(day the order fills, whether it fills right now at placement)."""
    order_day = effective_order_day(fund, now, side)
    if rules_for(fund).valuation is Valuation.BACKWARD:
        return order_day, order_day == now.astimezone(CAIRO_TZ).date()
    return next_business_day(fund, order_day, side), False


def is_supported(fund: Fund) -> bool:
    """Paper trading supports EGP funds only."""
    return rules_for(fund).currency == "EGP"


@dataclass(frozen=True)
class FundRules:
    """Paper bookkeeping for fund orders (fees). Defaults: no fees."""

    fee_bps: float = 0.0
    flat_fee: float = 0.0

    def fee(self, value: float) -> float:
        """Fee in EGP for a fund subscription or redemption of ``value`` EGP."""
        if value <= 0:
            return 0.0
        return round(self.flat_fee + value * self.fee_bps / 10_000, 2)

    def subscription_reserve(self, units: int, order_price: float) -> float:
        """Cash reserved at placement: the order amount plus its fees."""
        amount = units * order_price
        return round(amount + self.fee(amount), 2)

    def units_to_buy(self, requested: int, price: float, reserved: float) -> int:
        """Largest whole n <= requested with n x price + fees(n x price) <= reserved."""
        if price <= 0:
            return 0
        units = min(requested, math.floor(reserved / price + _EPSILON))
        while units > 0 and units * price + self.fee(units * price) > reserved + _EPSILON:
            units -= 1
        return max(units, 0)

    def subscription_cost(self, units: int, price: float) -> tuple[float, float]:
        """(total charged, fees) for buying ``units`` at ``price``."""
        amount = units * price
        fees = self.fee(amount)
        return round(amount + fees, 2), fees

    def redemption_proceeds(self, units: int, price: float) -> tuple[float, float]:
        """(cash paid out, fees) for redeeming ``units`` at ``price``."""
        amount = units * price
        fees = self.fee(amount)
        return round(amount - fees, 2), fees
