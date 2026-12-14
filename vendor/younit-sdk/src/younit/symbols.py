"""Ticker -> (marketId, stockID) symbol resolution cache.

The trading API uses integer ``stockId`` values in all trading endpoints.
End users work with human-readable ticker strings like ``"COMI"`` or ``"HBCO"``.

This module builds and maintains, per market, a mapping from uppercase ticker
symbols to their integer stockId, using ``GET /api/stocks/market/{marketId}``.
Several markets can be cached at once (by default EGX = 1 and NILEX = 18);
a ticker found in exactly one of them resolves without naming the market.

The cache is per-Client (not global) and lives for the Client's lifetime.
Call :meth:`Client.refresh_symbols` to rebuild it from the API.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from younit.exceptions import AmbiguousSymbol, InvalidSymbol
from younit.logging import get_logger

_log = get_logger(__name__)


class SymbolCache:
    """Maintains a ticker -> stockId lookup table per market.

    Built from ``GET /api/stocks/market/{marketId}``, which returns the
    complete list of stocks with their ``stockId`` and ``symbol`` (or
    ``reuterCode``) fields.

    Args:
        market_ids: Markets to cache. The first one is the primary market
            (the Client's ``default_market_id``): it must load; any other
            market may fail and is then recorded via :meth:`mark_failed`.
            A single int is accepted for a one-market cache.
    """

    def __init__(self, market_ids: Sequence[int] | int = 1) -> None:
        ids = (market_ids,) if isinstance(market_ids, int) else tuple(dict.fromkeys(market_ids))
        if not ids:
            raise ValueError("SymbolCache needs at least one market id")
        self._market_ids: tuple[int, ...] = ids
        self._symbol_to_id: dict[int, dict[str, int]] = {}
        self._id_to_symbol: dict[int, dict[int, str]] = {}
        self._names: dict[int, dict[str, str]] = {}
        self._failed: dict[int, str] = {}

    @property
    def market_ids(self) -> tuple[int, ...]:
        """Configured markets, primary first."""
        return self._market_ids

    @property
    def primary_market_id(self) -> int:
        """The market that must load (the Client's default market)."""
        return self._market_ids[0]

    @property
    def failed_markets(self) -> dict[int, str]:
        """Markets whose last load failed, mapped to the error text."""
        return dict(self._failed)

    @property
    def loaded_market_ids(self) -> set[int]:
        """Markets with a successful load (possibly older than a later failure)."""
        return set(self._symbol_to_id)

    @property
    def is_loaded(self) -> bool:
        """True once the primary market is loaded and every other market was attempted.

        A market that failed to load counts as attempted, so it is not
        retried on every resolve; only an explicit reload retries it.
        """
        if self.primary_market_id not in self._symbol_to_id:
            return False
        return all(m in self._symbol_to_id or m in self._failed for m in self._market_ids)

    def load(self, stocks: list[dict[str, Any]], market_id: int | None = None) -> None:
        """Populate one market of the cache from the API's stock list.

        Replaces only that market's entries; other markets are kept.

        Args:
            stocks: List of stock objects from ``GET /api/stocks/market/{marketId}``.
                Each object needs ``stockId``/``id`` and ``symbol`` or ``reuterCode``;
                the company name (``stockName``, or ``name`` as production sends
                it, else ``shortName``) is kept for :meth:`name_for`.
            market_id: Market these stocks belong to. Defaults to the primary market.
        """
        mid = self.primary_market_id if market_id is None else market_id
        new_map: dict[str, int] = {}
        new_reverse: dict[int, str] = {}
        new_names: dict[str, str] = {}

        for stock in stocks:
            stock_id = stock.get("stockId") or stock.get("id")
            symbol = stock.get("symbol") or stock.get("Symbol")
            if not symbol:
                # API returns reuterCode like "COMI.CA" (sometimes with trailing
                # spaces); strip the whitespace and the exchange suffix.
                reuter = (stock.get("reuterCode") or "").strip()
                symbol = reuter.split(".")[0].strip() if reuter else None
            if stock_id is not None and symbol:
                key = str(symbol).strip().upper()
                new_map[key] = int(stock_id)
                new_reverse[int(stock_id)] = key
                # Production rows carry the company name in "name" (no "stockName").
                raw_name = stock.get("stockName") or stock.get("name") or stock.get("shortName")
                name = str(raw_name or "").strip()
                if name:
                    new_names[key] = name

        self._symbol_to_id[mid] = new_map
        self._id_to_symbol[mid] = new_reverse
        self._names[mid] = new_names
        self._failed.pop(mid, None)
        _log.info("symbol_cache_loaded", market_id=mid, symbol_count=len(new_map))

    def mark_failed(self, market_id: int, reason: str) -> None:
        """Record that a market failed to load.

        Entries from an earlier successful load of that market are kept.
        """
        self._failed[market_id] = reason

    def resolve(self, symbol: str, market_id: int | None = None) -> tuple[int, int]:
        """Resolve a ticker string to ``(market_id, stock_id)``.

        Args:
            symbol: Ticker string (case-insensitive, e.g. ``"COMI"`` or ``"hbco"``).
            market_id: Only look in this market. If None, search every cached
                market; the ticker must be listed in exactly one of them.

        Returns:
            ``(market_id, stock_id)``.

        Raises:
            InvalidSymbol: If the symbol is not found in the searched markets.
            AmbiguousSymbol: If ``market_id`` is None and the symbol is listed
                in more than one market.
            RuntimeError: If the cache has not been loaded yet.
        """
        if not self.is_loaded:
            raise RuntimeError(
                "Symbol cache is not loaded. This is an internal error — "
                "the Client should have loaded it on first use."
            )
        key = symbol.strip().upper()
        searched = self._market_ids if market_id is None else (market_id,)
        hits = [
            (mid, self._symbol_to_id[mid][key])
            for mid in searched
            if key in self._symbol_to_id.get(mid, {})
        ]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise AmbiguousSymbol(symbol, [mid for mid, _ in hits])
        failed = {mid: reason for mid, reason in self._failed.items() if mid in searched}
        raise InvalidSymbol(symbol, market_ids=searched, failed_markets=failed)

    def lookup(self, stock_id: int, market_id: int | None = None) -> str | None:
        """Look up the ticker symbol for a given stockId.

        Args:
            stock_id: Integer stockId to look up.
            market_id: Only look in this market. If None, search every cached market.

        Returns:
            The ticker string, or None if not found.
        """
        searched = self._market_ids if market_id is None else (market_id,)
        for mid in searched:
            symbol = self._id_to_symbol.get(mid, {}).get(stock_id)
            if symbol is not None:
                return symbol
        return None

    def name_for(self, symbol: str, market_id: int | None = None) -> str | None:
        """Company name of a ticker from the loaded stock lists.

        Never loads anything: returns None if the market is not loaded yet or
        the stock list has no name for the ticker.

        Args:
            symbol: Ticker string (case-insensitive).
            market_id: Only look in this market. If None, the first cached
                market (primary first) that has a name for the ticker.
        """
        key = symbol.strip().upper()
        searched = self._market_ids if market_id is None else (market_id,)
        for mid in searched:
            name = self._names.get(mid, {}).get(key)
            if name:
                return name
        return None

    def search(self, query: str) -> list[tuple[int, str, int]]:
        """Search every cached market for tickers containing the query string.

        This is a local search over the cached symbol maps (case-insensitive).

        Args:
            query: Search string to match against ticker symbols.

        Returns:
            List of ``(market_id, symbol, stock_id)`` tuples matching the query.
        """
        q = query.strip().upper()
        return [
            (mid, sym, sid)
            for mid in self._market_ids
            for sym, sid in self._symbol_to_id.get(mid, {}).items()
            if q in sym
        ]

    def all_symbols(self, market_id: int | None = None) -> list[str]:
        """Return the cached ticker symbols, sorted.

        Args:
            market_id: Only this market. If None, every cached market.
        """
        searched = self._market_ids if market_id is None else (market_id,)
        return sorted({sym for mid in searched for sym in self._symbol_to_id.get(mid, {})})
