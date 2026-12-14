"""The paper engine: fills paper orders in the background from streamed prices.

Run it in a terminal with ``uv run younit-paper`` (paper trading must be on).
While it runs:

- every 10 s it reloads the paper account and keeps one streaming quote
  subscription per symbol with Open stock orders (new ones subscribed, ones
  without open orders unsubscribed);
- on each streamed price it fills resting limit orders the price crosses
  (:meth:`~younit.paper.broker.PaperBroker.on_price`; no price lookup);
- every 30 s it runs the broker's sync (DAY/GTD expiry after the close, due
  fund orders); it checks resting orders against ``Client.live_price`` only
  while its price stream is down, as a fallback until it reconnects;
- outside market hours it holds no subscriptions and only syncs.

Only one engine runs per account: it holds ``paper/<trading_id>/.engine.lock``
for its whole life. Ctrl+C stops it cleanly. The MCP server runs one in a
background thread (:class:`BackgroundEngine`) when paper trading is on.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from filelock import FileLock, Timeout

from younit.exceptions import EFGError
from younit.logging import get_logger
from younit.models.streaming import SymbolUpdate
from younit.paper.broker import OPEN, PaperBroker
from younit.paper.store import ENGINE_LOCK_FILE

if TYPE_CHECKING:
    from younit.streaming.client import StreamingClient

_log = get_logger(__name__)

REFRESH_SECONDS = 10.0
SYNC_SECONDS = 30.0
RECONNECT_SECONDS = 30.0
MAX_WAIT_SECONDS = 1.0  # short waits keep Ctrl+C responsive on Windows
ALREADY_RUNNING_MESSAGE = "A paper engine is already running for this account."
PAPER_OFF_MESSAGE = (
    "Paper trading is off, so the paper engine will not start. "
    "Set EFG_PAPER_TRADING=true in your .env and run it again."
)

WatchKey = tuple[int, int]  # (market_id, stock_id)


class EngineAlreadyRunning(EFGError):  # noqa: N818
    """Another paper engine holds this account's engine lock."""


class QuoteStream(Protocol):
    """The streaming calls the engine needs (one quote subscription per stock)."""

    def subscribe(self, stock_id: int, on_last: Callable[[float], None]) -> object: ...

    def unsubscribe(self, handle: object) -> None: ...

    def is_connected(self) -> bool: ...

    def reset(self) -> None: ...


class ClientQuoteStream:
    """:class:`QuoteStream` over the SDK's Lightstreamer client (SymbolStatistics)."""

    def __init__(self, streaming: StreamingClient) -> None:
        self._streaming = streaming

    def subscribe(self, stock_id: int, on_last: Callable[[float], None]) -> object:
        from younit.streaming.parsers import SYMBOL_FIELDS

        def _on_update(raw: dict[str, str | None]) -> None:
            last = SymbolUpdate(raw).last
            if last is not None:
                on_last(last)

        # By stock ID, not ticker: orders keep the stock ID of their own market.
        return self._streaming.subscribe_raw(
            mode="MERGE",
            item=f"sy{stock_id}",
            fields=SYMBOL_FIELDS,
            on_update=_on_update,
            stream_type="SymbolStatistics",
        )

    def unsubscribe(self, handle: object) -> None:
        self._streaming.unsubscribe(handle)  # type: ignore[arg-type]

    def is_connected(self) -> bool:
        return self._streaming.is_connected()

    def reset(self) -> None:
        self._streaming.disconnect()


def describe(line: dict[str, Any]) -> str | None:
    """One printable line for a fill, expiry or fund execution; None for other events."""
    event = line.get("event")
    order = line.get("order")
    if not isinstance(order, dict) or event not in ("fill", "expiry", "reject"):
        return None
    stamp = _clock_text(line.get("time"))
    side = "Buy" if order.get("side") == "buy" else "Sell"
    order_id = order.get("order_id")
    if order.get("kind") == "fund":
        fund = order.get("name") or f"fund {order.get('fund_id')}"
        if event == "reject":
            reason = order.get("reject_reason") or "rejected"
            return f"{stamp}  Fund order {order_id} rejected: {side} {fund}. {reason}"
        if event != "fill":
            return None
        return (
            f"{stamp}  Fund order {order_id} executed: {side} {order.get('filled_quantity')} "
            f"units of {fund} at {_num(order.get('average_price'))} EGP, "
            f"fee {_num(order.get('fees'))} EGP"
        )
    what = f"{side} {order.get('quantity')} {order.get('symbol')}"
    if event == "fill":
        return (
            f"{stamp}  Filled {order_id}: {what} at {_num(order.get('average_price'))} EGP, "
            f"fee {_num(order.get('fees'))} EGP"
        )
    if event == "expiry":
        return f"{stamp}  Expired {order_id}: {what} at {_num(order.get('price'))} EGP"
    return None


def _clock_text(stamp: object) -> str:
    if isinstance(stamp, str):
        try:
            return datetime.fromisoformat(stamp).strftime("%H:%M:%S")
        except ValueError:
            pass
    return time.strftime("%H:%M:%S")


def _num(value: object) -> str:
    return f"{value:,.2f}" if isinstance(value, (int, float)) else "-"


class PaperEngine:
    """Watches streamed prices and fills paper orders for one account.

    Args:
        broker: The account's broker.
        stream: Quote subscriptions (:class:`ClientQuoteStream` in real use).
        account: Shown in the start line.
        out: Where the engine prints its lines.
        monotonic: Clock for the 10 s refresh and the 30 s sync.
    """

    def __init__(
        self,
        broker: PaperBroker,
        stream: QuoteStream,
        *,
        account: str,
        out: Callable[[str], None] = print,
        monotonic: Callable[[], float] = time.monotonic,
        refresh_seconds: float = REFRESH_SECONDS,
        sync_seconds: float = SYNC_SECONDS,
        reconnect_seconds: float = RECONNECT_SECONDS,
    ) -> None:
        self._broker = broker
        self._stream = stream
        self._account = account
        self._out = out
        self._monotonic = monotonic
        self._refresh_seconds = refresh_seconds
        self._sync_seconds = sync_seconds
        self._reconnect_seconds = reconnect_seconds
        self._engine_lock = FileLock(str(broker.account_dir / ENGINE_LOCK_FILE), timeout=0)
        self._prices: queue.Queue[tuple[str, int, float]] = queue.Queue()
        self._watched: dict[WatchKey, tuple[str, object]] = {}
        self._next_refresh = 0.0
        self._next_sync = 0.0
        self._next_reconnect = 0.0
        self._stream_down = False
        self._running = False

    @property
    def lock_path(self) -> Path:
        return Path(self._engine_lock.lock_file)

    @property
    def watched_symbols(self) -> list[str]:
        """Symbols with a live quote subscription, sorted."""
        return sorted(symbol for symbol, _ in self._watched.values())

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Take the engine lock, subscribe and print the start line.

        Raises:
            EngineAlreadyRunning: Another engine runs for this account.
        """
        self._broker.account_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._engine_lock.acquire()
        except Timeout:
            raise EngineAlreadyRunning(ALREADY_RUNNING_MESSAGE) from None
        self._running = True
        try:
            orders = self._broker.active_orders()
            self._refresh(orders)
            self._sync()
        except BaseException:
            self.stop()
            raise
        now = self._monotonic()
        self._next_refresh = now + self._refresh_seconds
        self._next_sync = now + self._sync_seconds
        market = "open" if self._broker.market_open() else "closed"
        self._out(
            f"Paper engine running for account {self._account}: "
            f"{len(orders)} open orders, watching {len(self._watched)} symbols "
            f"(market {market}). Press Ctrl+C to stop."
        )

    def stop(self) -> None:
        """Unsubscribe everything and release the engine lock (safe to call twice)."""
        if not self._running:
            return
        self._running = False
        for _symbol, handle in self._watched.values():
            try:
                self._stream.unsubscribe(handle)
            except Exception as exc:
                _log.warning("paper_engine_unsubscribe_failed", error=type(exc).__name__)
        self._watched.clear()
        self._engine_lock.release(force=True)
        self._out("Paper engine stopped.")

    def run(self, stop: threading.Event | None = None) -> None:
        """Start, then work until ``stop`` is set (or Ctrl+C); always stops cleanly."""
        stop = stop if stop is not None else threading.Event()
        self.start()
        try:
            while not stop.is_set():
                self.step()
                wait = min(self._next_refresh, self._next_sync) - self._monotonic()
                self._process_one(timeout=min(max(wait, 0.0), MAX_WAIT_SECONDS))
        finally:
            self.stop()

    # ------------------------------------------------------------------
    # One round of work
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Refresh and sync when due, then handle every streamed price waiting."""
        now = self._monotonic()
        if now >= self._next_refresh:
            self._next_refresh = now + self._refresh_seconds
            self._refresh()
        if now >= self._next_sync:
            self._next_sync = now + self._sync_seconds
            self._sync()
        while self._process_one(timeout=None):
            pass

    def _process_one(self, timeout: float | None) -> bool:
        try:
            if timeout is None:
                symbol, market_id, last = self._prices.get_nowait()
            else:
                symbol, market_id, last = self._prices.get(timeout=timeout)
        except queue.Empty:
            return False
        try:
            self._print(self._broker.on_price(symbol, market_id, last))
        except Exception as exc:
            _log.warning("paper_engine_price_failed", symbol=symbol, error=type(exc).__name__)
        return True

    def _sync(self) -> None:
        # Streamed prices fill resting orders; the live-price check is only a fallback while down.
        stream_up = not self._stream_down and self._stream.is_connected()
        try:
            self._print(self._broker.sync(check_resting=not stream_up))
        except Exception as exc:
            _log.warning("paper_engine_sync_failed", error=type(exc).__name__)

    def _print(self, lines: list[dict[str, Any]]) -> None:
        for line in lines:
            text = describe(line)
            if text is not None:
                self._out(text)

    def _refresh(self, orders: list[dict[str, Any]] | None = None) -> None:
        """Match the quote subscriptions to the symbols with Open stock orders."""
        try:
            if orders is None:
                orders = self._broker.active_orders()
            wanted: dict[WatchKey, str] = {}
            if self._broker.market_open():
                wanted = {
                    (int(o["market_id"]), int(o["stock_id"])): str(o["symbol"])
                    for o in orders
                    if o.get("kind") == "stock" and o.get("status") == OPEN
                }
        except Exception as exc:
            _log.warning("paper_engine_refresh_failed", error=type(exc).__name__)
            return

        if self._watched and not self._stream.is_connected():
            if not self._stream_down:
                self._out(f"{time.strftime('%H:%M:%S')}  Price stream disconnected; reconnecting.")
            self._stream_down = True
            self._watched.clear()
            try:
                self._stream.reset()
            except Exception as exc:
                _log.warning("paper_engine_stream_reset_failed", error=type(exc).__name__)

        for key in [k for k in self._watched if k not in wanted]:
            _symbol, handle = self._watched.pop(key)
            try:
                self._stream.unsubscribe(handle)
            except Exception as exc:
                _log.warning("paper_engine_unsubscribe_failed", error=type(exc).__name__)

        missing = [k for k in wanted if k not in self._watched]
        if not missing:
            return
        if self._stream_down and self._monotonic() < self._next_reconnect:
            return
        for key in missing:
            symbol = wanted[key]
            try:
                handle = self._stream.subscribe(key[1], self._on_last(symbol, key[0]))
            except Exception as exc:
                _log.warning("paper_engine_subscribe_failed", symbol=symbol, error=str(exc))
                if not self._stream_down:
                    self._out(
                        f"{time.strftime('%H:%M:%S')}  Price stream unavailable; "
                        "retrying (expiry and fund orders keep running)."
                    )
                self._stream_down = True
                self._next_reconnect = self._monotonic() + self._reconnect_seconds
                return
            self._watched[key] = (symbol, handle)
        if self._stream_down:
            self._stream_down = False
            self._out(f"{time.strftime('%H:%M:%S')}  Price stream reconnected.")

    def _on_last(self, symbol: str, market_id: int) -> Callable[[float], None]:
        # Runs on the stream's thread: only queue the price, the engine thread fills.
        def _put(last: float) -> None:
            self._prices.put((symbol, market_id, last))

        return _put


class BackgroundEngine:
    """Runs a :class:`PaperEngine` in a daemon thread (used by the MCP server).

    If another engine already holds the account's engine lock, it only reports
    that one is running and the thread ends; that engine fills the orders.
    """

    def __init__(self, engine: PaperEngine, out: Callable[[str], None] = print) -> None:
        self._engine = engine
        self._out = out
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="younit-paper-engine", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the engine (unsubscribe, release the lock) and wait for its thread."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            self._engine.run(self._stop)
        except EngineAlreadyRunning:
            self._out(f"{ALREADY_RUNNING_MESSAGE} It fills this account's paper orders.")
        except Exception as exc:
            _log.error("paper_engine_failed", error=type(exc).__name__)
            self._out(f"Paper engine stopped after an error ({type(exc).__name__}).")


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``younit-paper`` command."""
    import argparse

    from younit.client import Client

    parser = argparse.ArgumentParser(
        prog="younit-paper",
        description=(
            "Fill paper orders in the background from live prices. Uses the same .env "
            "as your scripts; paper trading must be on (EFG_PAPER_TRADING=true)."
        ),
    )
    parser.parse_args(argv)

    try:
        client = Client(lazy_auth=True, lazy_symbols=True)
    except EFGError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        if not client.paper_trading or client._paper is None:
            print(PAPER_OFF_MESSAGE, file=sys.stderr)
            return 2
        engine = PaperEngine(
            client._paper,
            ClientQuoteStream(client.streaming),
            account=client._settings.trading_id,
        )
        try:
            engine.run()
        except EngineAlreadyRunning as exc:
            print(str(exc), file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
