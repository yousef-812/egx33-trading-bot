"""Stock trading fees for paper trading."""

from __future__ import annotations

from dataclasses import dataclass

# Weighted average cost of a position includes the buy fees; sell fees reduce realized P&L.
INCLUDE_FEES_IN_AVG_COST = True


@dataclass(frozen=True)
class FeeModel:
    """Fees charged on every paper stock fill, buys and sells alike.

    Default: an order value under 2,000 EGP pays a flat 2 EGP; otherwise
    10 bps commission plus 5 bps stamp duty (15 bps in total).
    """

    flat_fee: float = 2.0
    flat_fee_below: float = 2_000.0
    commission_bps: float = 10.0
    stamp_duty_bps: float = 5.0

    def fee(self, value: float) -> float:
        """Fee in EGP for a fill of ``value`` EGP (quantity x price)."""
        if value <= 0:
            return 0.0
        if value < self.flat_fee_below:
            return self.flat_fee
        return round(value * (self.commission_bps + self.stamp_duty_bps) / 10_000, 2)
