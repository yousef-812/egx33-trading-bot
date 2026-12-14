"""Paper trading: real market data, orders and account simulated locally.

Turn it on with ``EFG_PAPER_TRADING=true`` or ``Client(paper_trading=True)``.
See ``younit/guides/en/paper-trading.md``.

This module stays light on purpose (the HTTP guard imports the error from
here); the broker is imported from :mod:`younit.paper.broker`.
"""

from __future__ import annotations

from younit.paper.errors import PaperAccountBusy, PaperTradingGuardError
from younit.paper.fees import FeeModel

__all__ = ["FeeModel", "PaperAccountBusy", "PaperTradingGuardError"]
