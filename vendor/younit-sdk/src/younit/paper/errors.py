"""Errors raised only in paper trading mode."""

from __future__ import annotations

from younit.exceptions import EFGError


class PaperTradingGuardError(EFGError):
    """An order request reached the HTTP layer while paper trading is on.

    Paper mode simulates every order locally. This error means a request to
    one of the six order endpoints was about to be sent; it was refused and
    never left this computer.
    """


class PaperAccountBusy(EFGError):  # noqa: N818
    """Another program held the paper account's lock for too long.

    Every program using the same paper account takes a lock file while it
    reads and changes the account. This error means the lock was not free
    within the timeout; nothing was changed.
    """
