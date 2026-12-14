"""MCP server entry point for the Younit Trading API.

Exposes every SDK method as an MCP tool. The LLM (Claude Desktop, Claude Code,
or any MCP client) can use these tools to:
- Fetch market data (quotes, movers, trending stocks)
- Query portfolio and account information
- Place and manage orders (when not in read-only mode)
- Query mutual funds

Safety settings (all via environment variables):
- ``EFG_MCP_READONLY=false``       — REQUIRED to enable write tools; the server is
                                     read-only unless this is explicitly "false"
- ``EFG_MCP_MAX_ORDER_VALUE_EGP``  — caps single order value in EGP
- ``EFG_MCP_MAX_DAILY_ORDERS``     — circuit breaker on daily order count

Start with stdio (default for Claude Desktop)::

    younit-mcp

Start with SSE (for networked deployment)::

    younit-mcp --transport sse --port 8080
"""

from __future__ import annotations

import argparse
import functools
import math
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from importlib import resources
from typing import Any, Literal, TypeVar

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from younit import trade_tape as _trade_tape
from younit.client import Client
from younit.exceptions import AuthError, ConfigError, EFGError, RateLimited
from younit.fund_rules import Valuation, rules_for
from younit.mcp_server.safety import (
    FUND_PRICE_UNAVAILABLE_MESSAGE,
    DailyOrderCounter,
    FundPriceCache,
    SafetySettings,
    check_order_inputs,
    check_order_value,
)
from younit.models.funds import Fund
from younit.models.streaming import OrderUpdate, Subscription, SymbolUpdate
from younit.paper.engine import BackgroundEngine, ClientQuoteStream, PaperEngine

# ---------------------------------------------------------------------------
# Server and state initialisation
# ---------------------------------------------------------------------------

GUIDE_INSTRUCTIONS = (
    "You are connected to Younit, EFG Hermes's trading API for the Egyptian Exchange (EGX, "
    "including NILEX). Prices are in EGP and times are Cairo time.\n"
    "For anything specific to Younit or EFG Hermes (limits, order rules, fund rules, errors, "
    "setup, the SDK and this connector), use the Younit guides (younit_guide) as the source "
    "of truth. If a guide and your general knowledge disagree, the guide wins. Do not invent "
    "Younit limits, fees or rules that are not in the guides or returned by a tool; if the "
    "guides do not cover something, say so.\n"
    "For everything else (trading ideas, strategy, coding, general market concepts), answer "
    "as you normally would, and feel free to build on the guides with your own explanation "
    "and examples. Answer in the user's language."
)
INSTALL_INSTRUCTIONS = (
    "When the user asks to download, install or set up the Younit SDK or repo, follow "
    'younit_guide("install") step by step, starting with step 0. Ask for the folder. Never '
    "ask for the API key or trading ID in the chat; never print .env."
)
SAFETY_INSTRUCTIONS = (
    "Orders use real money. Order tools exist only when read-only mode is off, and the server "
    "caps each order's value and the number of orders per day; get_safety_settings shows the "
    "current settings. Limits per account: orders 20 per minute and 4 per second (amends and "
    "cancels count); reads 200 per minute; heavy reads 20 per minute each. If a tool reports "
    "rate limited, wait at least 60 seconds and do not retry in a loop. Never retry an order "
    "tool that timed out or failed: call list_orders first to check whether it was placed. "
    "Stock order tools report the status from the live order stream. If the status is "
    "unknown, check with streaming_orders(order_id) or list_orders; never resend an order to "
    "find out. Fund orders are processed at the daily price; check them later with "
    "list_orders."
)
INSTRUCTIONS = f"{GUIDE_INSTRUCTIONS}\n{INSTALL_INSTRUCTIONS}\n{SAFETY_INSTRUCTIONS}"
RATE_LIMITED_MESSAGE = (
    "Rate limited by Younit. Wait at least 60 seconds before the next call; "
    "do not retry immediately."
)
STATUS_UNKNOWN_HINT = (
    "Status not confirmed yet. Call streaming_orders(order_id=...) or list_orders to check. "
    "Do not place the order again."
)
FUND_ORDER_HINT = (
    "Fund orders are processed at the fund's daily price, not instantly. Check the status "
    "later with list_orders or the fund order history; do not place the order again."
)
STREAMING_ORDERS_MAX_TIMEOUT = 30.0
# market_status and streaming_quote waits are kept within these bounds (seconds).
TOOL_MIN_TIMEOUT = 1.0
TOOL_MAX_TIMEOUT = 30.0
# SymbolUpdate fields left out of streaming_quote results.
_STREAMING_QUOTE_HIDDEN = frozenset({"session_close"})
PAPER_INSTRUCTIONS = (
    "PAPER TRADING is on: orders are simulated locally with a paper account; "
    "no real orders are sent."
)
PAPER_RESET_CONFIRM_MESSAGE = (
    "This erases the paper account (cash, positions, orders, history; a backup is kept). "
    "Ask the user to confirm, then call again with confirm=True."
)

app = FastMCP("younit", instructions=INSTRUCTIONS)

# These are initialised in main() after argument parsing
_client: Client | None = None
_safety: SafetySettings | None = None
_startup_error: str | None = None
_paper: bool = False
_paper_engine: BackgroundEngine | None = None
_order_counter: DailyOrderCounter = DailyOrderCounter()
# Funds are listed on market 1; fund orders carry no market.
_FUND_MARKET_ID = 1
# Forward funds are valued for the cap at the fund-list price x this buffer, because
# their real price (the end-of-day NAV of the order day) is not known yet.
FORWARD_FUND_PRICE_BUFFER = 1.05
NON_EGP_FUND_CAP_MESSAGE = (
    "This fund is priced in USD; the order value cap is in EGP, so USD fund orders are "
    "refused while EFG_MCP_MAX_ORDER_VALUE_EGP is set."
)
_fund_prices: FundPriceCache = FundPriceCache()

_F = TypeVar("_F", bound=Callable[..., Any])


def _tool() -> Callable[[_F], _F]:
    """Register a tool; a 429 becomes one clear tool error (no retry inside the server)."""

    def decorator(fn: _F) -> _F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            try:
                return fn(*args, **kwargs)
            except RateLimited:
                raise ToolError(RATE_LIMITED_MESSAGE) from None

        app.tool()(wrapper)
        return wrapper  # type: ignore[return-value]

    return decorator


def _get_client() -> Client:
    """Get the initialised SDK client."""
    if _client is None:
        raise RuntimeError(_startup_error or "MCP server not initialised. Call main() first.")
    return _client


def _get_safety() -> SafetySettings:
    """Get the safety settings."""
    if _safety is None:
        raise RuntimeError("MCP server not initialised. Call main() first.")
    return _safety


def _mark_paper(result: dict[str, Any]) -> dict[str, Any]:
    """Add ``"paper": true`` to an order tool result in paper trading mode."""
    if _paper:
        result["paper"] = True
    return result


def _fetch_fund_list() -> list[Fund]:
    try:
        return list(_get_client().list_funds(market_id=_FUND_MARKET_ID))
    except RateLimited:
        raise
    except Exception:
        raise ValueError(FUND_PRICE_UNAVAILABLE_MESSAGE) from None


def _fund_cap_price(fund: Fund) -> float:
    """Price used for the cap: the fund-list price, plus a buffer for forward funds.

    Forward funds are priced at the end of the order day, which is not known yet.
    """
    nav = float(fund.nav or 0.0)
    if rules_for(fund).valuation is Valuation.FORWARD:
        return nav * FORWARD_FUND_PRICE_BUFFER
    return nav


def _check_fund_order(fund_id: int, qty: int, price: float, safety: SafetySettings) -> None:
    """Value a fund order from the fund list and its rules, never the price the AI sends.

    The AI's price is still checked (it is sent with the order) but never used for
    the cap.
    """
    check_order_inputs(qty, price)
    if safety.max_order_value_egp > 0:
        fund = _fund_prices.fund(fund_id, _fetch_fund_list)
        if rules_for(fund).currency != "EGP":
            raise ValueError(NON_EGP_FUND_CAP_MESSAGE)
        check_order_value(qty, _fund_cap_price(fund), safety)


# ---------------------------------------------------------------------------
# Shared live order stream (stock orders only)
# ---------------------------------------------------------------------------


def _update_dict(update: OrderUpdate) -> dict[str, Any]:
    return {slot: getattr(update, slot) for slot in update.__slots__}


def _matches(update: OrderUpdate, order_id: int | str) -> bool:
    # UNCONFIRMED live: order_number is assumed to equal the REST order ID.
    return (update.order_number or "").strip() == str(order_id)


class _OrderStream:
    """One shared ActiveOrders subscription for the stock order tools.

    Streaming problems never stop, delay (beyond ``up_timeout``) or change an order:
    every method here swallows streaming errors and reports "not up" instead.
    """

    def __init__(
        self,
        *,
        up_timeout: float = 3.0,
        status_timeout: float = 8.0,
        idle_timeout: float = 300.0,
        buffer_size: int = 200,
        poll_interval: float = 0.05,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.up_timeout = up_timeout
        self.status_timeout = status_timeout
        self.idle_timeout = idle_timeout
        self._poll_interval = poll_interval
        self._clock = clock
        self._cond = threading.Condition()
        # (sequence number, time received, update); the sequence orders updates exactly.
        self._updates: deque[tuple[int, float, OrderUpdate]] = deque(maxlen=buffer_size)
        self._seq = 0
        self._client: Client | None = None
        self._sub: Subscription | None = None
        self._failed = False
        self._starter: threading.Thread | None = None
        self._generation = 0
        self._idle_timer: threading.Timer | None = None

    def mark(self) -> int:
        """Position in the update sequence; later updates have a higher number."""
        with self._cond:
            return self._seq

    # -- subscription lifecycle ---------------------------------------------

    def ensure_up(self, client: Client) -> bool:
        """Start (or restart) the subscription and wait up to ``up_timeout`` for it.

        Returns:
            True if the subscription is up. Never raises.
        """
        try:
            self.touch()
            old: tuple[Client | None, Subscription | None] = (None, None)
            with self._cond:
                sub = self._sub
                if sub is not None and not self._failed and _is_subscribed(sub):
                    return True
                healthy = sub is not None and not self._failed and _is_active(sub)
                starting = self._starter is not None and self._starter.is_alive()
                need_start = not healthy and not starting
                if need_start:
                    old = self._detach_locked()
            if need_start:
                _safe_unsubscribe(*old)  # never two order subscriptions at once
                with self._cond:
                    self._start_locked(client)
            deadline = self._clock() + self.up_timeout
            while True:
                with self._cond:
                    sub = self._sub
                    failed = self._failed
                if sub is not None and _is_subscribed(sub):
                    return True
                if failed or self._clock() >= deadline:
                    return False
                time.sleep(self._poll_interval)
        except Exception:  # streaming must never affect the order
            return False

    def is_up(self) -> bool:
        with self._cond:
            sub = self._sub
            failed = self._failed
        return sub is not None and not failed and _is_subscribed(sub)

    def _start_locked(self, client: Client) -> None:
        self._generation += 1
        generation = self._generation
        self._client = client
        self._failed = False

        def _subscribe() -> None:
            try:
                sub = client.streaming.subscribe_orders(
                    on_update=self._on_update, on_error=self._on_error
                )
            except Exception:
                with self._cond:
                    if generation == self._generation:
                        self._failed = True
                return
            with self._cond:
                if generation == self._generation:
                    self._sub = sub
                    return
            # Stopped or restarted meanwhile: never keep a second subscription.
            _safe_unsubscribe(client, sub)

        self._starter = threading.Thread(target=_subscribe, name="younit-order-stream", daemon=True)
        self._starter.start()

    def _detach_locked(self) -> tuple[Client | None, Subscription | None]:
        sub, client = self._sub, self._client
        self._sub = None
        return client, sub

    def stop(self) -> None:
        """Unsubscribe (idle timeout, shutdown or client close). Safe to call any time."""
        with self._cond:
            self._generation += 1  # a starter still running unsubscribes its result
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            old = self._detach_locked()
            self._updates.clear()
            self._failed = False
        _safe_unsubscribe(*old)

    def touch(self) -> None:
        """(Re)start the idle timer: unsubscribe after ``idle_timeout`` without a call."""
        with self._cond:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
            timer = threading.Timer(self.idle_timeout, self.stop)
            timer.daemon = True
            self._idle_timer = timer
            timer.start()

    # -- updates --------------------------------------------------------------

    def _on_update(self, update: OrderUpdate) -> None:
        with self._cond:
            self._seq += 1
            self._updates.append((self._seq, self._clock(), update))
            self._cond.notify_all()

    def _on_error(self, _exc: Exception) -> None:
        with self._cond:
            self._failed = True  # reconnect on the next stock order call
            self._cond.notify_all()

    def _latest_locked(self, order_id: int | None, after: int | None) -> OrderUpdate | None:
        for seq, _received, update in reversed(self._updates):
            if after is not None and seq <= after:
                break
            if order_id is None or _matches(update, order_id):
                return update
        return None

    def wait_for(
        self, order_id: int | None, after: int | None, timeout: float
    ) -> OrderUpdate | None:
        """Newest buffered or new update for ``order_id`` after sequence ``after``."""
        deadline = self._clock() + timeout
        with self._cond:
            while True:
                found = self._latest_locked(order_id, after)
                if found is not None:
                    return found
                remaining = deadline - self._clock()
                if remaining <= 0:
                    return None
                self._cond.wait(min(remaining, 0.5))


def _is_subscribed(sub: Subscription) -> bool:
    try:
        return bool(sub._ls_subscription.isSubscribed())
    except Exception:
        return False


def _is_active(sub: Subscription) -> bool:
    # Lightstreamer keeps an active subscription and resubscribes after a reconnect.
    try:
        return bool(sub._ls_subscription.isActive())
    except Exception:
        return False


def _safe_unsubscribe(client: Client | None, sub: Subscription | None) -> None:
    if client is None or sub is None:
        return
    try:
        client.streaming.unsubscribe(sub)
    except Exception as exc:
        print(f"Order stream unsubscribe failed ({type(exc).__name__}).", file=sys.stderr)


_order_stream = _OrderStream()


def _start_order_stream(client: Client) -> tuple[bool, int]:
    """Make sure the shared stream is up before a stock order is sent (max 3 s)."""
    up = _order_stream.ensure_up(client)
    return up, _order_stream.mark()


def _with_live_status(
    result: dict[str, Any], order_id: int | None, stream_up: bool, sent_after: int
) -> dict[str, Any]:
    """Add the order's status from the live stream, or "unknown" with a hint."""
    update = None
    if stream_up and order_id is not None:
        try:
            update = _order_stream.wait_for(order_id, sent_after, _order_stream.status_timeout)
        except Exception:
            update = None
    try:
        _order_stream.touch()  # idle time counts from the end of the last stock order call
    except Exception:  # noqa: S110 - the idle timer must never affect the order result
        pass
    if update is None:
        result["live_status"] = "unknown"
        result["hint"] = STATUS_UNKNOWN_HINT
    else:
        result["live_status"] = {
            "status_ui": update.status_ui,
            "executed_quantity": update.executed_quantity,
            "quantity": update.quantity,
        }
    return result


# ---------------------------------------------------------------------------
# Read-only tools (always registered)
# ---------------------------------------------------------------------------


@_tool()
def quote(symbol: str) -> dict[str, Any]:
    """Get the current price snapshot for an EGX-listed stock.

    Use this for the allowed order price range (min/max prices in EGP) and the
    trading flags before placing an order.
    This is a snapshot and can show the previous close during market hours.
    For the current price, today's change or volume, use streaming_quote.

    Args:
        symbol: EGX ticker code (e.g. "COMI" for Commercial International Bank,
            "HRHO" for EFG Hermes, "ETEL" for Telecom Egypt). Always uppercase.

    Returns:
        Dict with:
        - stock_id: Internal stock identifier
        - symbol: Ticker code
        - name: Stock name
        - last: Last price in EGP. Can be the previous close during market
          hours; for the current price use streaming_quote
        - min_price: Minimum allowed limit order price in EGP
        - max_price: Maximum allowed limit order price in EGP
        - is_intraday: True if T+0 intraday trading is supported
        - is_tplus1: True if settlement is T+1
        - market_id: Market identifier (1 = EGX, 18 = NILEX)
        - market_name: "EGX" or "NILEX"
    """
    return _get_client().quote(symbol).model_dump()


@_tool()
def market_status(market_id: int = 1, timeout_seconds: float = 8.0) -> str:
    """Check whether the EGX market is currently open or closed, live.

    Uses the live MarketStatistics stream — there is no REST endpoint for
    this. Safe to call for read-only tools regardless of current market
    hours; a closed market just means quotes/movers reflect the last session.

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.
        timeout_seconds: Max seconds to wait for a live status update before
            giving up, between 1 and 30. Default 8 seconds.

    Returns:
        "open" or "closed" if a recognized status arrived in time,
        "unknown" if an unrecognized status code arrived, or
        "unreachable" if no update arrived at all within the timeout.
    """
    return _get_client().market_status(market_id=market_id, timeout=_clamp_timeout(timeout_seconds))


def _clamp_timeout(seconds: float) -> float:
    """Keep a tool's wait between 1 and 30 seconds (non-numbers get the minimum)."""
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds):
        return TOOL_MIN_TIMEOUT
    return max(TOOL_MIN_TIMEOUT, min(float(seconds), TOOL_MAX_TIMEOUT))


@_tool()
def get_safety_settings() -> dict[str, Any]:
    """Get the MCP server's effective safety settings (read-only; no credentials).

    Use this to find out whether order tools are available and what limits
    apply before attempting an order.

    Returns:
        Dict with:
        - read_only: True if order tools (buy, sell, amend, cancel) are not available
        - max_order_value_egp: Maximum value (qty x limit price) of one order in EGP.
          0 means no cap. While the cap is on, market orders are rejected.
        - max_daily_orders: Maximum orders the server sends per day (Cairo time).
          0 means no limit.
        - orders_sent_today: Orders this server has sent today (Cairo time). Resets
          at midnight Cairo time and when the server restarts.
    """
    safety = _get_safety()
    return {
        "read_only": safety.readonly,
        "max_order_value_egp": safety.max_order_value_egp,
        "max_daily_orders": safety.max_daily_orders,
        "orders_sent_today": _order_counter.count,
    }


@_tool()
def account_info() -> dict[str, Any]:
    """Get the authenticated client's account information.

    The email address and mobile number are masked (for example a***@domain and
    +20******1234); the full values are never sent.

    Returns:
        Dict with the client's account details.
    """
    info = _get_client().account_info().model_dump()
    info["email"] = _mask_email(info.get("email"))
    info["mobile"] = _mask_mobile(info.get("mobile"))
    return info


def _mask_email(email: object) -> str | None:
    if not isinstance(email, str) or not email.strip():
        return None
    local, sep, domain = email.strip().partition("@")
    if not sep or not local or not domain:
        return "***"
    return f"{local[0]}***@{domain}"


def _mask_mobile(mobile: object) -> str | None:
    if not isinstance(mobile, str) or not mobile.strip():
        return None
    digits = re.sub(r"\D", "", mobile)
    if len(digits) <= 6:
        return "***"
    prefix = "+" if mobile.strip().startswith("+") else ""
    return f"{prefix}{digits[:2]}{'*' * (len(digits) - 6)}{digits[-4:]}"


@_tool()
def list_orders(market_id: int = 1) -> list[dict[str, Any]]:
    """List the client's open and recent orders (read-only).

    Use this before sending an order again after an order tool timed out or
    failed: the order may already have reached the exchange.

    Args:
        market_id: Market identifier. 1 = EGX (default), 18 = NILEX.

    Returns:
        List of order rows as returned by the API (OrderId, StockId, Quantity,
        Price, Status, ...).
    """
    return _get_client().list_orders(market_id=market_id)


# ---------------------------------------------------------------------------
# Guides (MCP resources and the younit_guide tool)
# ---------------------------------------------------------------------------

# Every guide, served as younit://guides/<name>; files live in younit/guides/en/.
GUIDE_LANGUAGE = "en"
GUIDE_FILES: dict[str, str] = {
    "readme": "README.md",
    "install": "install.md",
    "getting-started": "getting-started.md",
    "sdk-overview": "sdk-overview.md",
    "trading-setup": "trading-setup.md",
    "good-practices": "good-practices.md",
    "rate-limits": "rate-limits.md",
    "market-data": "market-data.md",
    "orders": "orders.md",
    "funds": "funds.md",
    "errors-and-fixes": "errors-and-fixes.md",
    "mcp-setup": "mcp-setup.md",
    "paper-trading": "paper-trading.md",
    "fair-trading": "fair-trading.md",
}
# younit_guide topics; keep in step with the Literal on younit_guide().
GUIDE_TOPICS: dict[str, str] = {
    "setup": "trading-setup.md",
    "good-practices": "good-practices.md",
    "rate-limits": "rate-limits.md",
    "fair-trading": "fair-trading.md",
    "paper-trading": "paper-trading.md",
    "getting-started": "getting-started.md",
    "errors-and-fixes": "errors-and-fixes.md",
    "market-data": "market-data.md",
    "orders": "orders.md",
    "funds": "funds.md",
    "mcp-setup": "mcp-setup.md",
    "sdk-overview": "sdk-overview.md",
    "install": "install.md",
}
GuideTopic = Literal[
    "setup",
    "good-practices",
    "rate-limits",
    "fair-trading",
    "paper-trading",
    "getting-started",
    "errors-and-fixes",
    "market-data",
    "orders",
    "funds",
    "mcp-setup",
    "sdk-overview",
    "install",
]


def _read_guide(filename: str) -> str:
    """Read a guide shipped in the package (works from an installed wheel)."""
    guides = resources.files("younit").joinpath("guides", GUIDE_LANGUAGE)
    return guides.joinpath(filename).read_text(encoding="utf-8")


def _guide_reader(filename: str) -> Callable[[], str]:
    def _guide() -> str:
        return _read_guide(filename)

    return _guide


def _register_guide_resources() -> None:
    for name, filename in GUIDE_FILES.items():
        app.resource(
            f"younit://guides/{name}",
            name=f"guide-{name}",
            description=f"Younit guide: {filename}",
            mime_type="text/markdown",
        )(_guide_reader(filename))


_register_guide_resources()


@_tool()
def younit_guide(topic: GuideTopic) -> str:
    """Return a Younit guide as Markdown text (read-only).

    The guides are the source of truth for Younit limits, order and fund rules,
    errors, setup, the SDK and this connector.

    Args:
        topic: "install" (download and install the SDK, step by step), "getting-started",
            "sdk-overview", "setup" (enrolling the computer),
            "good-practices", "rate-limits", "market-data", "orders", "funds",
            "errors-and-fixes", "mcp-setup", "fair-trading", or any other topic
            listed in this tool's input schema.
    """
    filename = GUIDE_TOPICS.get(topic)
    if filename is None:
        raise ValueError(f"Unknown topic {topic!r}. Use one of: {', '.join(GUIDE_TOPICS)}.")
    return _read_guide(filename)


@_tool()
def portfolio() -> dict[str, Any]:
    """Get the client's portfolio summary: cash, margin, and buying power.

    Shows available cash balances and margin details in EGP.
    Use this to check how much capital is available before placing orders.

    Returns:
        Dict with CashDetails (available/blocked/total in EGP) and
        MarginDetails, plus total portfolio value and buying power.
    """
    return _get_client().portfolio().model_dump()


@_tool()
def positions() -> list[dict[str, Any]]:
    """Get the client's current open stock positions on EGX.

    Shows all stocks currently held, with quantity, average cost, current
    price, market value, and unrealised P&L in EGP.

    Returns:
        List of position dicts. Each includes stock_id, symbol, quantity,
        average_price (EGP), current_price (EGP), market_value (EGP),
        unrealized_pnl (EGP), unrealized_pnl_pct (%).
    """
    return [p.model_dump() for p in _get_client().positions()]


@_tool()
def position(symbol: str) -> dict[str, Any] | None:
    """Get the client's position for a specific EGX stock.

    Args:
        symbol: EGX ticker code (e.g. "COMI"). Always uppercase.

    Returns:
        Position dict if the client holds this stock, or null if no position.
        Position includes quantity, average_price (EGP), current_price (EGP),
        market_value (EGP), unrealized_pnl (EGP).
    """
    pos = _get_client().position(symbol)
    return pos.model_dump() if pos else None


@_tool()
def positions_split(market_id: int = 1) -> dict[str, Any]:
    """Get the client's positions, reliably split into stocks vs funds.

    Works around a confirmed backend bug where positions() mixes stock and
    fund rows together, with fund rows reporting is_fund=False and a
    garbled symbol. Use this instead of positions() whenever you need to
    tell stock holdings apart from fund holdings, or to find fund
    positions at all (fund_positions() is confirmed to return empty for
    this account even when real fund holdings exist).

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.

    Returns:
        Dict with "stock_positions" and "fund_positions", each a list of
        position dicts (quantity, average_price (EGP), current_price (EGP),
        market_value (EGP), unrealized_pnl (EGP)). For fund_positions
        entries, use "name" for display, not "symbol" (confirmed garbled).
    """
    stock_positions, fund_positions = _get_client().positions_split(market_id=market_id)
    return {
        "stock_positions": [p.model_dump() for p in stock_positions],
        "fund_positions": [p.model_dump() for p in fund_positions],
    }


@_tool()
def buying_power(symbol: str) -> dict[str, Any]:
    """Get buying power and profile information for a specific EGX stock.

    Returns the available buying power in EGP and the profile_id required
    for order placement. This is step 1 of the order placement workflow.

    Args:
        symbol: EGX ticker code (e.g. "COMI"). Always uppercase.

    Returns:
        Dict with profile_id (integer, required for orders), profile_name,
        buying_power (EGP, available to buy this stock), and
        certificates_quantity_held (shares currently held).
    """
    return _get_client().buying_power(symbol).model_dump()


@_tool()
def top_movers(market_id: int = 1, limit: int = 50) -> list[dict[str, Any]]:
    """Get today's top gaining and losing stocks on EGX, computed live.

    Returns EVERY actively-tradeable stock on the market, sorted by percentage
    change descending — gainers first, losers last. Take the first few items
    for top gainers, the last few for top losers. Computed the same way the
    official EFG app does it (live snapshot bursts over the streaming feed),
    NOT a REST lookup — this call takes a few seconds (roughly 1-6+ seconds
    depending on market size) rather than returning instantly, so only use it
    when the user actually needs current movers, not for every message.

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.
        limit: NOT a result-count cap — every tradeable stock is always
            returned regardless of this value. This controls the internal
            batch size (how many stocks are subscribed to concurrently per
            round of live snapshots) and trades off speed against concurrent
            load: higher = fewer round trips = faster, but more simultaneous
            subscriptions at once. Default 50 (a few seconds total for the
            full market). Leave at the default unless you have a specific
            reason to change it.

    Returns:
        List of mover dicts covering the full tradeable universe, sorted by
        change_pct descending. Each has stock_id, symbol, name, last (EGP),
        change (EGP), and change_pct (%). May be shorter than the full
        universe if a few symbols' snapshots didn't arrive in time.
    """
    return [asdict(m) for m in _get_client().get_top_movers(market_id=market_id, limit=limit)]


@_tool()
def trending_stocks(market_id: int = 1) -> list[dict[str, Any]]:
    """Get the trending stocks on EGX right now.

    Returns stocks with high recent activity or social/algorithmic momentum.

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.

    Returns:
        List of stock info dicts with symbol, last price (EGP), change_pct (%),
        volume (shares), security_class_name (e.g. "LocalSecurity_IN", "OTC";
        null if unclassified), and is_same_day_eligible (bool; whether this
        stock can be closed same-day via sell(settlement="t0")).
    """
    return [s.model_dump() for s in _get_client().trending_stocks(market_id=market_id)]


@_tool()
def search_stocks(query: str) -> list[dict[str, Any]]:
    """Search for EGX stocks by ticker symbol substring.

    Local search over the cached symbol map — no API call, instant results.
    Useful for finding a ticker code when you know part of the company name
    abbreviation. Example: query "COM" might return "COMI" (Commercial Intl Bank).

    Args:
        query: Search string matched against EGX ticker symbols (case-insensitive).
            e.g. "COM", "EFG", "HRHO".

    Returns:
        List of matching stock info dicts with symbol, stock_id,
        security_class_name (e.g. "LocalSecurity_IN", "OTC"; null if
        unclassified), and is_same_day_eligible (bool; whether this stock
        can be closed same-day via sell(settlement="t0")).
    """
    return [s.model_dump() for s in _get_client().search_stocks(query)]


@_tool()
def get_order(order_id: int) -> dict[str, Any]:
    """Get an order's details (quantity, price, expiry). It has no status.

    The response never includes the order's status, and it can fail for orders
    that are already closed (filled, cancelled or expired). To check whether an
    order was accepted, filled or cancelled, use list_orders or
    streaming_orders(order_id=...) instead.

    Args:
        order_id: The numeric order identifier (integer).

    Returns:
        Dict with order_id, stock_id, operation_type (Buy/Sell), quantity (shares),
        price (EGP, null for market orders), filled_quantity (shares), and
        expire_date. status is always null.
    """
    return _get_client().get_order(order_id).model_dump(mode="json")


@_tool()
def funds(market_id: int = 1) -> list[dict[str, Any]]:
    """List all available mutual funds on EGX.

    Returns information about EFG-listed mutual funds including NAV per unit
    in EGP, minimum subscription, and risk level classification.

    Args:
        market_id: Market identifier. 1 = EGX. Default 1.

    Returns:
        List of fund dicts with fund_id, name, nav (EGP per unit),
        minimum_subscription (EGP), currency, and risk_level.
    """
    return [f.model_dump(mode="json") for f in _get_client().list_funds(market_id=market_id)]


@_tool()
def fund_performance(fund_id: int, market_id: int = 1, filter_type: int = 3) -> dict[str, Any]:
    """Get performance chart data for a mutual fund.

    Args:
        fund_id: Internal fund identifier (integer). Get from funds().
        market_id: Market identifier. 1 = EGX. Default 1.
        filter_type: Time range filter. Exact values pending backend confirmation.
            Default 3.

    Returns:
        Dict with fund_id, filter_type, and chart_data (list of date/value pairs,
        where value is NAV in EGP).
    """
    result = _get_client().fund_performance(
        fund_id=fund_id, market_id=market_id, filter_type=filter_type
    )
    return result.model_dump(mode="json")


@_tool()
def fund_positions(market_id: int = 1) -> list[dict[str, Any]]:
    """Get the client's current open fund positions.

    WARNING: confirmed live to return an empty list for this account even
    when real fund holdings exist (a backend-side issue with the underlying
    endpoint). Use positions_split() instead until this is resolved — its
    "fund_positions" half reliably reflects real holdings.

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.

    Returns:
        List of fund position dicts (fund_id, name, quantity,
        qty_valid_for_sale, average_price, market_price, currency). Likely
        empty — see warning above.
    """
    return [p.model_dump() for p in _get_client().fund_positions(market_id=market_id)]


@_tool()
def stock_info(symbol: str) -> dict[str, Any]:
    """Get detailed trading information for a specific EGX stock.

    Returns the same data as quote() — current price, allowed limit order
    price range, and trading flags. Use this when you want to look up
    a stock's trading parameters by ticker before placing an order.

    Args:
        symbol: EGX ticker code (e.g. "COMI", "HRHO", "ETEL"). Always uppercase.

    Returns:
        Dict with symbol, last price (EGP), min_price (EGP), max_price (EGP),
        change (EGP), change_pct (%), volume (shares), is_intraday, is_tplus1.
    """
    return _get_client().stock_info(symbol).model_dump()


@_tool()
def list_stocks(market_id: int = 1) -> list[dict[str, Any]]:
    """List all stocks available on EGX.

    Returns the complete set of listed stocks with their ticker symbols and
    internal stock IDs. Useful for discovering available tickers, and for
    checking a stock's same-day (T0) eligibility before attempting a
    settlement="t0" sell (see the sell() tool).

    Args:
        market_id: Market identifier. 1 = EGX (Egypt Stock Exchange). Default 1.

    Returns:
        List of stock dicts, each with stock_id (integer), symbol (ticker
        string), security_class_name (e.g. "LocalSecurity_IN", "OTC"; null
        if unclassified — a temporary snapshot-derived field, not live data),
        and is_same_day_eligible (bool; True only if the stock is on the
        live Intraday tradeable list — OTC stocks are never eligible).
    """
    return [s.model_dump() for s in _get_client().list_stocks(market_id=market_id)]


@_tool()
def list_by_class(class_names: list[str]) -> list[dict[str, Any]]:
    """List EGX stocks filtered by one or more security classifications.

    Args:
        class_names: One or more security_class_name values to include (OR
            logic — a stock matching ANY of them is included), e.g.
            ["OTC"] or ["LocalSecurity_IN", "LocalSecurity_OUT"]. See
            list_stocks()'s security_class_name field for recognized
            values. An unrecognized value raises an error rather than
            silently returning nothing.

    Returns:
        List of stock dicts (same shape as list_stocks()) whose
        security_class_name is in class_names.
    """
    return [s.model_dump() for s in _get_client().list_by_class(*class_names)]


@_tool()
def list_same_day_eligible() -> list[dict[str, Any]]:
    """List all EGX stocks eligible for same-day (T0) trading.

    Thin convenience wrapper equivalent to filtering list_stocks() by
    is_same_day_eligible=True. Use this to quickly find candidates for a
    sell(settlement="t0") order instead of filtering list_stocks() yourself.

    Returns:
        List of stock dicts (same shape as list_stocks()), all with
        is_same_day_eligible=True.
    """
    return [s.model_dump() for s in _get_client().list_same_day_eligible()]


@_tool()
def list_otc() -> list[dict[str, Any]]:
    """List all OTC-classified EGX stocks.

    Equivalent to list_by_class(["OTC"]). OTC stocks are never eligible for
    same-day (T0) settlement.

    Returns:
        List of stock dicts (same shape as list_stocks()), all with
        security_class_name == "OTC".
    """
    return [s.model_dump() for s in _get_client().list_otc()]


@_tool()
def historical_prices(
    symbol: str,
    period: str = "Month",
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Get historical OHLCV (open/high/low/close/volume) price data for an EGX stock.

    Useful for charting, trend analysis, and building price context before
    making a trading decision.

    Args:
        symbol: EGX ticker code (e.g. "COMI"). Always uppercase.
        period: Candle size, not a look-back window: one candle per "Day",
            "Week", "Month" (default) or "Year". Choose the range with
            date_from and date_to.
        date_from: Start date in YYYY-MM-DD format (e.g. "2026-06-05").
        date_to: End date in YYYY-MM-DD format (e.g. "2026-06-30").

    Returns:
        List of candle dicts, oldest first. Each candle has:
        - date: ISO datetime string
        - open: Usually the previous candle's close (not the first trade), so it
          can lie outside that candle's high/low
        - high: Highest price in EGP
        - low: Lowest price in EGP
        - close: Last trade price of the period in EGP
        - volume: Number of shares traded in this period
        Today's daily candle appears on the next trading day; for today's
        prices use quote or streaming_quote.
    """
    candles = _get_client().historical_prices(
        symbol=symbol, period=period, date_from=date_from, date_to=date_to
    )
    return [c.model_dump(mode="json") for c in candles]


@_tool()
def today_candles(symbol: str, minutes: int = 15) -> dict[str, Any]:
    """Today's intraday candles built from the exchange trade tape. Use this for today's real open and intraday prices; historical_prices only has past days and its open is the previous close.

    Args:
        symbol: EGX ticker code (e.g. "COMI"). Always uppercase.
        minutes: Candle size in minutes: 1, 5, 15 (default), 30, 60, or a
            multiple of 60 up to 270.

    Returns:
        Dict with:
        - symbol: Ticker code
        - minutes: Candle size in minutes
        - open: Today's real opening price in EGP (the first trade), or null if
          there are no trades yet today
        - volume: Shares traded today so far
        - trades: Number of trades today so far
        - candles: List of candles, oldest first, each with timestamp (candle
          start, Cairo time), open, high, low, close and volume
        Empty candles and null open before the open or on a holiday.
    """  # noqa: E501
    _trade_tape.validate_minutes(minutes)
    trades = _get_client()._today_trades(symbol)
    candles = _trade_tape.build_candles(trades, minutes)
    return {
        "symbol": symbol.strip().upper(),
        "minutes": minutes,
        "open": trades[0][1].price if trades else None,
        "volume": sum(float(t.volume or 0) for _, t in trades),
        "trades": len(trades),
        "candles": [c.model_dump(mode="json") for c in candles],
    }


@_tool()
def streaming_quote(symbol: str, timeout_seconds: float = 5.0) -> dict[str, Any] | None:
    """Get a single real-time price snapshot for an EGX stock via the live feed.

    Connects to the Lightstreamer streaming feed, waits for the first live
    update, and returns it. Use this for the current price: quote() is a REST
    snapshot whose last price can be the previous close during market hours.

    Args:
        symbol: EGX ticker code (e.g. "COMI"). Always uppercase.
        timeout_seconds: How long to wait for a live update before giving up,
            between 1 and 30 seconds. Default 5 seconds. Increase if the market
            is illiquid.

    Returns:
        Dict with the live update, or null if no update was received within the
        timeout. Main fields:
        - symbol: Ticker code
        - last: Last traded price in EGP (the current price)
        - previous_close: Previous session's closing price in EGP
        - change: Price change from the previous close in EGP
        - change_pct: Price change from the previous close in percent
        - volume: Shares traded today
        - value: Value traded today in EGP
        - trades_count: Number of trades today
        - bid: Best bid price in EGP
        - ask: Best ask price in EGP
        - min_price: Lowest allowed order price today in EGP
        - max_price: Highest allowed order price today in EGP
        - open: On this feed it equals the previous close, not the first
          trade of the day
        - high: Today's high in EGP
        - low: Today's low in EGP
        - last_updated: Time of the update
        Fields the feed did not send in this update are null.
    """
    client = _get_client()
    event: threading.Event = threading.Event()
    result: list[dict[str, Any]] = []

    def _on_update(update: SymbolUpdate) -> None:
        if not result:
            # session_close (m_ClosePrice) is left out: easy to mistake for the previous close.
            result.append(
                {
                    slot: getattr(update, slot)
                    for slot in update.__slots__
                    if slot not in _STREAMING_QUOTE_HIDDEN
                }
            )
            event.set()

    sub = client.streaming.subscribe_quote(symbol, on_update=_on_update)
    event.wait(timeout=_clamp_timeout(timeout_seconds))
    client.streaming.unsubscribe(sub)
    return result[0] if result else None


@_tool()
def streaming_orders(
    timeout_seconds: float = 5.0, order_id: int | None = None
) -> dict[str, Any] | None:
    """Get a real-time order status update from the live order feed (stock orders).

    Use this to check a stock order whose status was "unknown". If order_id is
    given, only updates for that order are returned. Never resend an order to
    find out its status.

    Args:
        timeout_seconds: How long to wait for an update, at most 30 seconds.
            Default 5 seconds. Returns null if no update is received.
        order_id: Only return updates for this order (optional).

    Returns:
        Dict with order update data (order_number, status_ui, quantity,
        executed_quantity, etc.) or null if no update within the timeout.
    """
    timeout = timeout_seconds if math.isfinite(timeout_seconds) else 0.0
    timeout = max(0.0, min(timeout, STREAMING_ORDERS_MAX_TIMEOUT))

    # Reuse the shared subscription when it is up: never two order subscriptions.
    if _order_stream.is_up():
        update = _order_stream.wait_for(order_id, None, timeout)
        return _update_dict(update) if update is not None else None

    client = _get_client()
    event: threading.Event = threading.Event()
    result: list[dict[str, Any]] = []

    def _on_update(update: OrderUpdate) -> None:
        if not result and (order_id is None or _matches(update, order_id)):
            result.append(_update_dict(update))
            event.set()

    sub = client.streaming.subscribe_orders(on_update=_on_update)
    try:
        event.wait(timeout=timeout)
    finally:
        _safe_unsubscribe(client, sub)
    return result[0] if result else None


# ---------------------------------------------------------------------------
# Write tools (only registered when NOT in read-only mode)
# ---------------------------------------------------------------------------


def _register_write_tools() -> None:
    """Register write tools with the MCP server.

    Called only when EFG_MCP_READONLY is explicitly "false". Otherwise the LLM
    never sees these tools — they are not registered at all.
    """

    @_tool()
    def buy(symbol: str, qty: int, limit: float | None = None) -> dict[str, Any]:
        """Place a buy order for an EGX-listed stock.

        If this times out or fails, do not retry; call list_orders first.

        Implements the full 3-call order placement flow automatically:
        fetches buying power (to get profileId), validates limit price against
        allowed range, then places the order.

        Safety controls apply:
        - EFG_MCP_MAX_ORDER_VALUE_EGP: Rejects if qty * limit exceeds cap.
          While the cap is active, market orders (no limit) are rejected;
          a limit price is required.
        - EFG_MCP_MAX_DAILY_ORDERS: Rejects if daily order count reached

        Args:
            symbol: EGX ticker code (e.g. "COMI" for Commercial Intl Bank).
                Always uppercase. Use search_stocks() to find tickers.
            qty: Number of shares to buy (positive integer, e.g. 100).
            limit: Limit price in EGP (e.g. 82.5). Required while the order
                value cap is active; if omitted, the order is rejected. (With
                the cap disabled, omitting it places a market order at the
                current ask price.) The price must be within the stock's
                allowed range (see quote()).

        Returns:
            Dict with the order: order_id, symbol, stock_id, operation_type,
            quantity (shares), price (EGP), is_market_price, filled_quantity and
            status_text (the status read right after placing, or "Placed; status
            unknown, check list_orders"), plus:
            - live_status: the order's status from the live order stream
              ({status_ui, executed_quantity, quantity}), or "unknown" if no
              update arrived within 8 seconds.
            - hint (only when live_status is "unknown"): check with
              streaming_orders(order_id=...) or list_orders; do not place the
              order again.

        Raises error if:
        - Ticker not found
        - Limit price out of allowed range
        - Insufficient buying power
        - Order rejected by exchange
        - Safety limit exceeded
        """
        safety = _get_safety()
        client = _get_client()
        check_order_value(qty, limit, safety)
        _order_counter.reserve(safety)
        stream_up, sent_after = _start_order_stream(client)
        result = client.buy(symbol=symbol, qty=qty, limit=limit).model_dump(mode="json")
        return _mark_paper(_with_live_status(result, result.get("order_id"), stream_up, sent_after))

    @_tool()
    def sell(
        symbol: str, qty: int, limit: float | None = None, settlement: str = "t2"
    ) -> dict[str, Any]:
        """Place a sell order for an EGX-listed stock.

        If this times out or fails, do not retry; call list_orders first.

        Implements the full 3-call order placement flow automatically.

        Safety controls apply:
        - EFG_MCP_MAX_ORDER_VALUE_EGP: Rejects if qty * limit exceeds cap.
          While the cap is active, market orders (no limit) are rejected;
          a limit price is required.
        - EFG_MCP_MAX_DAILY_ORDERS: Rejects if daily order count reached

        Args:
            symbol: EGX ticker code (e.g. "COMI"). Always uppercase.
                The client must hold this stock to sell it.
            qty: Number of shares to sell (positive integer). Cannot exceed
                the quantity held (see position()).
            limit: Limit price in EGP. Required while the order value cap is
                active; if omitted, the order is rejected. (With the cap
                disabled, omitting it places a market sell at the current
                bid price.)
            settlement: Settlement timing, as a friendly string: "t2"
                (default, normal settlement), "t0" (or its alias
                "same_day", closes a position bought the same day), or
                "t1" (T+1 settlement). Same-day (t0) limit sells are fully
                supported, including at a specific limit price — not just
                market orders. Only stocks with is_same_day_eligible=True
                (see list_stocks()/trending_stocks()/search_stocks()) can
                actually be closed same-day; OTC-classified stocks
                (security_class_name == "OTC") are never eligible and the
                exchange will reject the order.

        Returns:
            Dict with the order: order_id, symbol, stock_id, operation_type,
            quantity (shares), price (EGP), is_market_price, filled_quantity and
            status_text (the status read right after placing, or "Placed; status
            unknown, check list_orders"), plus:
            - live_status: the order's status from the live order stream
              ({status_ui, executed_quantity, quantity}), or "unknown" if no
              update arrived within 8 seconds.
            - hint (only when live_status is "unknown"): check with
              streaming_orders(order_id=...) or list_orders; do not place the
              order again.
        """
        safety = _get_safety()
        client = _get_client()
        check_order_value(qty, limit, safety)
        _order_counter.reserve(safety)
        stream_up, sent_after = _start_order_stream(client)
        result = client.sell(symbol=symbol, qty=qty, limit=limit, settlement=settlement)
        dumped = result.model_dump(mode="json")
        return _mark_paper(_with_live_status(dumped, dumped.get("order_id"), stream_up, sent_after))

    @_tool()
    def buy_fund(fund_id: int, qty: int, price: float, is_ipo_fund: bool = False) -> dict[str, Any]:
        """Place a buy order for a mutual fund.

        If this times out or fails, do not retry; call list_orders first.

        Funds have no market-order concept — price is always required
        (unlike buy(), which allows an omitted limit for a market order).

        Safety controls apply:
        - EFG_MCP_MAX_ORDER_VALUE_EGP: Rejects if qty x the fund's latest price
          (from the fund list, not the price passed here; +5% for funds priced
          at the end of the day, i.e. all but money market) exceeds the cap
        - EFG_MCP_MAX_DAILY_ORDERS: Rejects if daily order count reached

        Args:
            fund_id: Internal fund identifier (integer). Get from funds().
            qty: Number of fund units to buy (positive integer).
            price: Order price in EGP — use the fund's current NAV (see funds()).
            is_ipo_fund: True if this is an IPO fund subscription. Default False.

        Returns:
            Dict with the order: order_id, fund_id, operation_type, quantity
            (units) and price, plus:
            - hint: fund orders are processed at the fund's daily price, not
              instantly; check the status later with list_orders or the fund
              order history and do not place the order again.
        """
        safety = _get_safety()
        client = _get_client()
        _check_fund_order(fund_id, qty, price, safety)
        _order_counter.reserve(safety)
        result = client.buy_fund(fund_id=fund_id, qty=qty, price=price, is_ipo_fund=is_ipo_fund)
        return _mark_paper({**result.model_dump(mode="json"), "hint": FUND_ORDER_HINT})

    @_tool()
    def sell_fund(fund_id: int, qty: int, price: float) -> dict[str, Any]:
        """Place a sell (redemption) order for a mutual fund.

        If this times out or fails, do not retry; call list_orders first.

        Safety controls apply:
        - EFG_MCP_MAX_ORDER_VALUE_EGP: Rejects if qty x the fund's latest price
          (from the fund list, not the price passed here; +5% for funds priced
          at the end of the day, i.e. all but money market) exceeds the cap
        - EFG_MCP_MAX_DAILY_ORDERS: Rejects if daily order count reached

        Args:
            fund_id: Internal fund identifier (integer). Get from
                fund_positions() or positions_split()'s "fund_positions".
            qty: Number of fund units to sell (positive integer). Cannot
                exceed qty_valid_for_sale on the held position.
            price: Order price in EGP — use the position's current market_price.

        Returns:
            Dict with the order: order_id, fund_id, operation_type, quantity
            (units) and price, plus:
            - hint: fund orders are processed at the fund's daily price, not
              instantly; check the status later with list_orders or the fund
              order history and do not place the order again.
        """
        safety = _get_safety()
        client = _get_client()
        _check_fund_order(fund_id, qty, price, safety)
        _order_counter.reserve(safety)
        result = client.sell_fund(fund_id=fund_id, qty=qty, price=price)
        return _mark_paper({**result.model_dump(mode="json"), "hint": FUND_ORDER_HINT})

    @_tool()
    def cancel_order(order_id: int) -> dict[str, Any]:
        """Cancel an open order.

        If this times out or fails, do not retry; call list_orders first.

        Only open (pending/active) orders can be cancelled. Already-filled
        or expired orders cannot be cancelled.

        Args:
            order_id: The numeric order identifier (integer).
                Get this from the response of buy(), sell(), or get_order().

        Returns:
            Dict with success (true if the cancellation was accepted) and
            order_id, plus:
            - live_status: the order's status from the live order stream
              ({status_ui, executed_quantity, quantity}), or "unknown" if no
              update arrived within 8 seconds.
            - hint (only when live_status is "unknown"): check with
              streaming_orders(order_id=...) or list_orders; do not place the
              order again.
        """
        client = _get_client()
        stream_up, sent_after = _start_order_stream(client)
        success = client.cancel_order(order_id)
        return _mark_paper(
            _with_live_status(
                {"success": success, "order_id": order_id}, order_id, stream_up, sent_after
            )
        )

    @_tool()
    def cancel_fund_order(order_id: int) -> dict[str, Any]:
        """Cancel an open fund order.

        If this times out or fails, do not retry; call list_orders first.

        Uses the dedicated fund cancel endpoint — separate from
        cancel_order(), which is for stocks.

        Args:
            order_id: The numeric fund order identifier (integer).
                Get this from the response of buy_fund() or sell_fund().

        Returns:
            Dict with success (true if the cancellation was accepted) and
            order_id, plus:
            - hint: fund orders are processed at the fund's daily price, not
              instantly; check the status later with list_orders or the fund
              order history and do not place the order again.
        """
        success = _get_client().cancel_fund_order(order_id)
        return _mark_paper({"success": success, "order_id": order_id, "hint": FUND_ORDER_HINT})

    @_tool()
    def amend_order(
        order_id: int,
        qty: int | None = None,
        price: float | None = None,
    ) -> dict[str, Any]:
        """Amend an open order (change quantity and/or limit price).

        If this times out or fails, do not retry; call list_orders first.

        At least one of qty or price must be provided.

        Safety controls apply:
        - EFG_MCP_MAX_ORDER_VALUE_EGP: Rejects if the resulting qty * price
          (after applying this amendment) exceeds cap — checked against the
          order's state AFTER the amendment, not its original placed value,
          so this cannot be bypassed by placing a small order and then
          amending it upward.

        Args:
            order_id: The numeric order identifier (integer).
            qty: New quantity in shares (positive integer). If omitted,
                keeps the current quantity.
            price: New limit price in EGP. If omitted, keeps the current price.

        Returns:
            Dict with success (true if the amendment was accepted) and order_id,
            plus:
            - live_status: the order's status from the live order stream
              ({status_ui, executed_quantity, quantity}), or "unknown" if no
              update arrived within 8 seconds.
            - hint (only when live_status is "unknown"): check with
              streaming_orders(order_id=...) or list_orders; do not place the
              order again.
        """
        if qty is None and price is None:
            return _mark_paper(
                {"success": False, "error": "At least one of qty or price must be provided."}
            )
        check_order_inputs(qty, price)
        client = _get_client()
        safety = _get_safety()
        current = client.get_order(order_id)
        effective_qty = qty if qty is not None else current.quantity
        # A market order has no price (None or 0), so its value is unknown.
        effective_price = price if price is not None else (current.price or None)
        if safety.max_order_value_egp > 0:
            if effective_qty is None:
                raise ValueError(
                    "Cannot verify the amended order value against the MCP server safety "
                    "cap because the current quantity is unknown. Pass qty explicitly."
                )
            check_order_value(effective_qty, effective_price, safety)
        stream_up, sent_after = _start_order_stream(client)
        success = client.amend_order(order_id, qty=qty, price=price)
        return _mark_paper(
            _with_live_status(
                {"success": success, "order_id": order_id}, order_id, stream_up, sent_after
            )
        )


def _register_paper_reset() -> None:
    """Register paper_reset (paper trading mode with write tools enabled only)."""

    @_tool()
    def paper_reset(cash: float = 500000, confirm: bool = False) -> dict[str, Any] | str:
        """Erase the PAPER trading account and start again with `cash` EGP.

        Only exists while paper trading is on. Never affects a real account.
        Without confirm=True nothing happens: ask the user to confirm first.

        Args:
            cash: Starting cash in EGP for the new paper account (default 500000).
            confirm: Must be True to reset. Only pass True after the user confirmed.

        Returns:
            Without confirm=True: a message asking for the user's confirmation.
            With confirm=True: the new paper balance (cash and total_balance in EGP).
        """
        if not confirm:
            return PAPER_RESET_CONFIRM_MESSAGE
        summary = _get_client().paper_reset(cash)
        return {
            "paper": True,
            "reset": True,
            "cash": summary.total_cash,
            "total_balance": summary.total_balance,
            "currency": summary.currency,
        }


_WRITE_TOOL_NAMES = (
    "buy",
    "sell",
    "amend_order",
    "buy_fund",
    "sell_fund",
    "cancel_order",
    "cancel_fund_order",
)


def _remove_write_tools() -> None:
    for name in _WRITE_TOOL_NAMES:
        if app._tool_manager.get_tool(name) is not None:
            app.remove_tool(name)


def configure_write_tools(safety: SafetySettings) -> bool:
    """Register or remove the write tools according to ``safety.readonly``.

    Returns:
        True if write tools are registered, False if the server is read-only.
    """
    if safety.readonly:
        _remove_write_tools()
        return False
    _register_write_tools()
    return True


def configure_paper(enabled: bool, write_tools: bool) -> None:
    """Apply paper trading mode: instructions, ``"paper": true`` results, paper_reset.

    Args:
        enabled: Paper trading is on for the SDK client.
        write_tools: Write tools are registered (EFG_MCP_READONLY=false).
            paper_reset is registered only when both are true.
    """
    global _paper
    _paper = enabled
    app._mcp_server.instructions = (
        f"{INSTRUCTIONS} {PAPER_INSTRUCTIONS}" if enabled else INSTRUCTIONS
    )
    registered = app._tool_manager.get_tool("paper_reset") is not None
    if enabled and write_tools:
        if not registered:
            _register_paper_reset()
    elif registered:
        app.remove_tool("paper_reset")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for the ``younit-mcp`` console script.

    Parses transport arguments, initialises the SDK client from environment
    variables, and starts the MCP server.
    """
    global _client, _safety, _startup_error, _paper_engine

    parser = argparse.ArgumentParser(
        description="Younit Trading API — MCP Server",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Environment variables (required):
  TRADING_ID            Trading identifier
  API_KEY               Public-key authentication secret

Safety settings (optional; set in the environment or in .env in the working
directory, environment variables take precedence):
  EFG_MCP_READONLY             default: true (read-only). Write tools (buy, sell,
                               amend, cancel) are registered ONLY when this is
                               explicitly set to "false"; any other value or unset
                               keeps the server read-only
  EFG_MCP_MAX_ORDER_VALUE_EGP  integer EGP cap per order (default: 1000; 0 disables).
                               While active, market orders (no limit price) are rejected
  EFG_MCP_MAX_DAILY_ORDERS  orders per day (default: 100); resets at midnight Cairo time and on server restart
  EFG_PAPER_TRADING            default: false. When true, orders are simulated locally with a
                               paper account (EFG_PAPER_CASH, default 500000 EGP); no real orders
                               are sent. The safety settings above still apply
        """,  # noqa: E501
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse"],
        default="stdio",
        help="Transport protocol (default: stdio)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port for SSE transport (default: 8080)",
    )
    args = parser.parse_args()

    # Initialise safety settings (environment, then .env)
    _safety = SafetySettings()

    # Initialise SDK client (reads credentials from env vars). On failure the
    # server stays up so the MCP handshake succeeds and every tool call reports
    # the problem. The message never includes credentials or server response text.
    try:
        _client = Client()
        _startup_error = None
    except AuthError as exc:
        _client = None
        _startup_error = "Authentication failed: check your Trading ID and API key."
        status = getattr(exc, "status_code", None)
        detail = f"{type(exc).__name__}, HTTP {status}" if status else type(exc).__name__
        print(f"{_startup_error} ({detail})", file=sys.stderr)
    except ConfigError as exc:
        _client = None
        _startup_error = f"Server failed to start: {exc.message}"
        print(_startup_error, file=sys.stderr)
    except EFGError as exc:
        _client = None
        _startup_error = f"Server failed to start ({type(exc).__name__}); see the server log."
        print(_startup_error, file=sys.stderr)

    # Register write tools only when not in read-only mode
    write_tools = configure_write_tools(_safety)
    if not write_tools:
        print(
            "EFG MCP server running in READ-ONLY mode (default). "
            "Write tools (buy, sell, cancel, amend) are not available; "
            "set EFG_MCP_READONLY=false to enable them.",
            file=sys.stderr,
        )
    paper = _client is not None and _client.paper_trading
    configure_paper(paper, write_tools)
    if paper:
        print(PAPER_INSTRUCTIONS, file=sys.stderr)
        _paper_engine = start_paper_engine(_client)

    # Start the server. The shared order stream is unsubscribed and the client
    # closed when the server stops, on every path.
    try:
        if args.transport == "stdio":
            app.run(transport="stdio")
        else:
            app.settings.port = args.port
            app.run(transport="sse")
    finally:
        shutdown()


def _stderr_line(text: str) -> None:
    # stdout carries the MCP protocol on stdio: engine lines go to stderr.
    print(text, file=sys.stderr, flush=True)


def start_paper_engine(client: Client | None) -> BackgroundEngine | None:
    """Start the paper engine in a background thread (paper trading only).

    If another engine already runs for the account (``uv run younit-paper`` or a
    second server), the thread only reports it and ends.
    """
    if client is None or not client.paper_trading or client._paper is None:
        return None
    engine = PaperEngine(
        client._paper,
        ClientQuoteStream(client.streaming),
        account=client._settings.trading_id,
        out=_stderr_line,
    )
    runner = BackgroundEngine(engine, out=_stderr_line)
    runner.start()
    return runner


def shutdown() -> None:
    """Stop the paper engine, unsubscribe the shared order stream, then close the client."""
    global _paper_engine
    if _paper_engine is not None:
        _paper_engine.stop()
        _paper_engine = None
    _order_stream.stop()
    if _client is not None:
        try:
            _client.close()
        except Exception as exc:
            print(f"Client close failed ({type(exc).__name__}).", file=sys.stderr)


if __name__ == "__main__":
    main()
