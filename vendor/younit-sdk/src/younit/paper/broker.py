"""PaperBroker: the paper account and every paper order rule.

Market data stays live (prices from the streaming feed via
``Client.live_price``, the fund list, the market status stream).
Orders, cash and positions are simulated here and saved by
:class:`~younit.paper.store.PaperStore`. Nothing is ever sent to the
order endpoints.

Work happens only inside calls: at the start of every call the broker
takes the account's file lock, reloads ``state.json`` (another program may
have changed it), expires finished DAY/GTD orders, fills resting limit
orders whose price was crossed, and executes due fund orders. The broker
starts no threads; the paper engine (:mod:`younit.paper.engine`) watches
streamed prices and calls :meth:`PaperBroker.on_price` and
:meth:`PaperBroker.sync` from outside.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

from younit.enums import OperationType
from younit.exceptions import InsufficientFunds, InvalidOrder, NotFound, OrderRejected
from younit.logging import get_logger
from younit.models.funds import Fund
from younit.models.market_data import LivePrice
from younit.models.orders import Order, OrderHistoryEntry
from younit.models.portfolio import BuyingPower, FundPosition, PortfolioSummary, Position
from younit.models.streaming import OrderUpdate, Subscription
from younit.paper.fees import INCLUDE_FEES_IN_AVG_COST, FeeModel
from younit.paper.funds import (
    NON_EGP_MESSAGE,
    REJECTED_PRICE_REASON,
    FundRules,
    fill_plan,
    is_supported,
)
from younit.paper.session import CAIRO_TZ, MarketSession, cairo_now, is_trading_day
from younit.paper.store import PaperStore

if TYPE_CHECKING:
    from younit.client import Client

_log = get_logger(__name__)

_T = TypeVar("_T")

PAPER_PROFILE_ID = -1
FUND_MARKET_ID = 1
QUOTE_CACHE_SECONDS = 2.0
CURRENCY = "EGP"
STATE_VERSION = 1

OPEN = "Open"
PENDING = "Pending"
FILLED = "Filled"
PARTIALLY_FILLED = "Partially Filled"
CANCELLED = "Cancelled"
EXPIRED = "Expired"
REJECTED = "Rejected"
_ACTIVE = frozenset({OPEN, PENDING})

MARKET_CLOSED_MESSAGE = (
    "The market is closed. Paper orders trade Sunday to Thursday, 10:00 to 14:30 Cairo time."
)
FUND_AMEND_MESSAGE = "Amending fund orders is not supported in paper trading."
NO_PRICE_MESSAGE = (
    "No current price for {symbol} right now, so the paper order was not placed or changed. "
    "Try again."
)
RESTING_ORDER_MESSAGE = (
    "This order fills only while a paper engine is running: run `uv run younit-paper` "
    "(or `uv run python -m younit.paper`) in another terminal and leave it open, or use "
    "Claude Desktop with the Younit extension. "
    "Run only one engine per account."
)
_EPSILON = 1e-9

PriceKey = tuple[str, int]  # (symbol, market_id)
LivePricesFn = Callable[[list[PriceKey]], Mapping[Any, LivePrice]]
ResolveFn = Callable[[str, int | None], tuple[int, int]]
FundsFn = Callable[[], list[Fund]]


class _PaperHandle:
    """Stands in for a Lightstreamer subscription (the MCP server checks these)."""

    def __init__(self) -> None:
        self.active = True

    def isSubscribed(self) -> bool:  # noqa: N802 - Lightstreamer method name
        return self.active

    def isActive(self) -> bool:  # noqa: N802 - Lightstreamer method name
        return self.active


def _money(value: float) -> float:
    return round(value, 2)


def _iso(when: datetime) -> str:
    return when.isoformat()


def _parse(stamp: object) -> datetime | None:
    if not isinstance(stamp, str):
        return None
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=CAIRO_TZ)


def _fund_order_due(order: dict[str, Any], now: datetime) -> bool:
    """True once the order's fill day (``due_on``, set from the fund rules) has come."""
    today = now.astimezone(CAIRO_TZ).date()
    try:
        return today >= date.fromisoformat(str(order["due_on"]))
    except (KeyError, ValueError):
        # Orders saved before fund rules existed: the first call on a later trading day.
        placed = (_parse(order.get("placed_at")) or now).astimezone(CAIRO_TZ).date()
        return today > placed and is_trading_day(today)


def _side_name(order: dict[str, Any]) -> str:
    return "Buy" if order["side"] == "buy" else "Sell"


def _held_symbols(state: dict[str, Any]) -> Iterable[PriceKey]:
    """(symbol, market_id) of every stock position in ``state``."""
    return {
        (str(p["symbol"]), int(p["market_id"]))
        for p in state.get("positions", {}).values()
        if int(p.get("quantity", 0)) > 0
    }


class PaperBroker:
    """Simulated broker for one paper account.

    Args:
        store: Where the account is saved.
        initial_cash: Starting cash for a new account, in EGP.
        resolve: ``(symbol, market_id) -> (market_id, stock_id)``.
        live_prices: ``[(symbol, market_id), ...] -> {(symbol, market_id): LivePrice}``:
            current prices from the streaming feed, fetched together
            (``Client._live_prices``). Symbols it cannot price are left out.
        list_funds: Returns the live fund list (market 1).
        session: Market session rules.
        default_market_id: Market used when a read gets no market_id.
        fees: Stock fees.
        fund_rules: Fund rules and fees.
        clock: Returns the current time (Africa/Cairo).
        monotonic: Monotonic clock for the 2 second price cache.
        name_for: ``(symbol, market_id) -> name or None``: company names from
            the symbol cache, without a network call. Fills names the live
            price leaves empty, and backfills held positions without one.
    """

    def __init__(
        self,
        *,
        store: PaperStore,
        initial_cash: float,
        resolve: ResolveFn,
        live_prices: LivePricesFn,
        list_funds: FundsFn,
        session: MarketSession,
        default_market_id: int = 1,
        fees: FeeModel | None = None,
        fund_rules: FundRules | None = None,
        clock: Callable[[], datetime] = cairo_now,
        monotonic: Callable[[], float] = time.monotonic,
        name_for: Callable[[str, int], str | None] | None = None,
    ) -> None:
        self._store = store
        self._resolve = resolve
        self._name_for_fn = name_for
        self._live_prices_fn = live_prices
        self._list_funds = list_funds
        self._session = session
        self._default_market_id = default_market_id
        self._fees = fees if fees is not None else FeeModel()
        self._fund_rules = fund_rules if fund_rules is not None else FundRules()
        self._clock = clock
        self._monotonic = monotonic
        self._lock = threading.RLock()
        self._dirty = False
        self._listeners: list[Subscription] = []
        self._prices: dict[PriceKey, tuple[float, LivePrice]] = {}
        # Prices fetched before the lock for the current call; the only prices used under it.
        self._fetched: dict[PriceKey, LivePrice] = {}
        # Last price seen per symbol: values positions when a fetch gets no price.
        self._last_known: dict[PriceKey, float] = {}
        self._funds_cache: tuple[float, dict[int, Fund]] | None = None
        # History lines written by the current call (fills, expiries, fund executions).
        self._finished: list[dict[str, Any]] = []
        self._resting_warned = False

        now = self._clock()
        with self._lock, store.locked():
            loaded = store.load()
            if loaded is None:
                loaded = self._fresh_state(initial_cash, next_order_id=-1, now=now)
                store.save(loaded)
            self._state: dict[str, Any] = loaded
            store.prune(now)

    @classmethod
    def from_client(cls, client: Client) -> PaperBroker:
        """Build the broker for a :class:`~younit.client.Client` (live market data)."""
        settings = client._settings
        return cls(
            store=PaperStore(settings.trading_id),
            initial_cash=settings.paper_cash,
            resolve=client._resolve,
            live_prices=client._live_prices,
            list_funds=lambda: client.list_funds(FUND_MARKET_ID),
            session=MarketSession(lambda timeout: client.market_status(timeout=timeout)),
            default_market_id=settings.default_market_id,
            name_for=client._symbols.name_for,
        )

    @property
    def account_dir(self) -> Path:
        """The paper account's folder (``paper/<trading_id>``)."""
        return self._store.directory

    # ------------------------------------------------------------------
    # Paper engine hooks (see younit.paper.engine)
    # ------------------------------------------------------------------

    def market_open(self) -> bool:
        """Whether paper orders can trade now (may read the market status stream)."""
        return self._session.is_open(self._clock())

    def active_orders(self) -> list[dict[str, Any]]:
        """Copies of the Open and Pending orders in ``state.json`` (no network call)."""
        with self._lock, self._store.locked():
            self._reload()
            if self._dirty:
                self._store.save(self._state)
                self._dirty = False
            return [dict(o) for o in self._sorted_orders() if o["status"] in _ACTIVE]

    def sync(self, *, check_resting: bool = True) -> list[dict[str, Any]]:
        """Run the normal sync now: expiry, resting fills, due fund orders.

        Args:
            check_resting: Check resting limit orders against the live price
                (``Client.live_price``). The paper engine passes False while its
                price stream is connected (streamed prices fill them) and True
                only while it is down.

        Returns:
            The history lines it wrote, oldest first.
        """
        return self._call(lambda now, events: list(self._finished), check_resting=check_resting)

    def on_price(self, symbol: str, market_id: int, last: float | None) -> list[dict[str, Any]]:
        """Fill resting limit orders on ``symbol`` that a streamed ``last`` price crosses.

        Same rules, fees and history as any other fill, at the limit price. The
        market check runs before the lock (it may read the market status stream);
        nothing under the lock makes a network call: no price lookup, no fund list.

        Returns:
            The history lines of the fills, oldest first.
        """
        if last is None or not math.isfinite(last) or last <= 0:
            return []
        now = self._clock()
        if not self._session.is_open(now):
            return []
        today = now.astimezone(CAIRO_TZ).date()
        events: list[dict[str, str | None]] = []
        try:
            with self._lock, self._store.locked():
                self._reload()
                self._finished = []
                try:
                    self._drop_old_orders(now)
                    for order in self._sorted_orders():
                        if (
                            order["kind"] == "stock"
                            and order["status"] == OPEN
                            and order["symbol"] == symbol
                            and order["market_id"] == market_id
                            # Not yet expired by the 30 s sync: never fill after its last day.
                            and self._last_session_day(order) >= today
                            and self._crosses(order, last)
                        ):
                            self._fill_stock(order, float(order["price"]), now, events)
                    return list(self._finished)
                finally:
                    if self._dirty:
                        self._store.save(self._state)
                        self._dirty = False
        finally:
            self._dispatch(events)

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------

    def place_order(
        self,
        symbol: str,
        qty: int,
        operation: OperationType,
        limit: float | None = None,
        expire: str = "day",
        expire_date: datetime | None = None,
        confirm: bool = True,
    ) -> Order:
        """Place a paper stock order (same arguments as ``Client.place_order``)."""
        resting = False
        ticker = symbol.strip().upper()
        priced = qty > 0 and (limit is None or (math.isfinite(limit) and limit > 0))

        def wants(state: dict[str, Any]) -> Iterable[PriceKey]:
            if not priced or not self._session.is_open(self._clock()):
                return ()
            market_id, _ = self._resolve(ticker, None)
            return ((ticker, market_id),)

        def action(now: datetime, events: list[dict[str, str | None]]) -> Order:
            nonlocal resting
            order = self._place_stock(
                symbol, qty, operation, limit, expire, expire_date, now, events
            )
            resting = order["status"] == OPEN
            return self._order_model(order, full=confirm)

        result = self._call(action, wants=wants)
        if resting:
            self._note_watcher(result.order_id)
        return result

    def amend_order(
        self, order_id: int, qty: int | None = None, price: float | None = None
    ) -> bool:
        """Change the quantity and/or limit price of an open paper stock order."""

        def wants(state: dict[str, Any]) -> Iterable[PriceKey]:
            order = state.get("orders", {}).get(str(order_id))
            if (
                (qty is None and price is None)
                or not isinstance(order, dict)
                or order.get("kind") != "stock"
                or order.get("status") not in _ACTIVE
                or not self._session.is_open(self._clock())
            ):
                return ()
            return ((order["symbol"], order["market_id"]),)

        def action(now: datetime, events: list[dict[str, str | None]]) -> bool:
            order = self._active_order(order_id, "amended")
            if order["kind"] == "fund":
                raise InvalidOrder(FUND_AMEND_MESSAGE)
            if qty is None and price is None:
                return True
            new_qty = order["quantity"] if qty is None else qty
            if new_qty <= 0:
                raise InvalidOrder(f"qty must be a positive integer, got {new_qty}")
            if order["is_market"] and price is not None:
                raise InvalidOrder("A market order has no price to amend.")
            new_price = order["price"] if price is None else price
            if not self._session.is_open(now):
                raise OrderRejected(MARKET_CLOSED_MESSAGE)
            quote = self._price(order["symbol"], order["market_id"])
            if quote is None:
                raise OrderRejected(NO_PRICE_MESSAGE.format(symbol=order["symbol"]))
            self._check_band(order["symbol"], new_price, quote)
            if order["side"] == "buy":
                need = self._buy_need(new_qty, new_price)
                free = self._free_cash(exclude=order["order_id"])
                if need > free + _EPSILON:
                    raise InsufficientFunds(self._cash_message(need, free))
                order["reserved_cash"] = need
            else:
                free_shares = self._free_shares(order["stock_id"], exclude=order["order_id"])
                if new_qty > free_shares:
                    raise InvalidOrder(
                        f"Not enough shares: the amended order sells {new_qty} "
                        f"{order['symbol']}, available {free_shares}."
                    )
            order["quantity"] = new_qty
            order["price"] = new_price
            order["updated_at"] = _iso(now)
            self._dirty = True
            events.append(self._event(order, "UPDATE"))
            if self._crosses(order, quote.last):
                self._fill_stock(order, float(order["price"]), now, events)
            return True

        return self._call(action, wants=wants)

    def cancel_order(self, order_id: int) -> bool:
        """Cancel an open paper order (stock or fund)."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> bool:
            order = self._active_order(order_id, "cancelled")
            self._finish(order, CANCELLED, now, events, history_event="cancel")
            return True

        return self._call(action)

    def place_fund_order(
        self, fund_id: int, qty: int, operation: OperationType, price: float
    ) -> Order:
        """Place a paper fund order; when it fills depends on the fund's rules."""
        pending = False

        def action(now: datetime, events: list[dict[str, str | None]]) -> Order:
            nonlocal pending
            if qty <= 0:
                raise InvalidOrder(f"qty must be a positive integer, got {qty}")
            if not math.isfinite(price) or price <= 0:
                raise InvalidOrder(f"price must be a positive number, got {price}")
            fund = self._listed_fund(fund_id)
            if not is_supported(fund):
                raise InvalidOrder(NON_EGP_MESSAGE)
            side = "buy" if operation == OperationType.BUY else "sell"
            due_on, fill_now = fill_plan(
                fund, now, "subscription" if side == "buy" else "redemption"
            )
            reserved_cash = 0.0
            if side == "buy":
                reserved_cash = self._fund_rules.subscription_reserve(qty, price)
                free = self._free_cash()
                if reserved_cash > free + _EPSILON:
                    raise InsufficientFunds(self._cash_message(reserved_cash, free))
            else:
                free_units = self._free_fund_units(fund_id)
                if qty > free_units:
                    raise InvalidOrder(
                        f"Not enough fund units: selling {qty} of fund {fund_id}, "
                        f"available {free_units}."
                    )
            order = self._new_order(
                kind="fund",
                side=side,
                operation=operation,
                quantity=qty,
                price=price,
                is_market=False,
                market_id=FUND_MARKET_ID,
                stock_id=None,
                fund_id=fund_id,
                symbol=None,
                name=fund.name or self._fund_name(fund_id),
                expire="day",
                expire_date=None,
                status=PENDING,
                reserved_cash=reserved_cash,
                now=now,
            )
            order["due_on"] = due_on.isoformat()
            events.append(self._event(order, "ADD"))
            if fill_now and fund.nav is not None and fund.nav > 0:
                # Backward (Money Market) fund before the cut-off: the price is known now.
                self._execute_fund(order, float(fund.nav), now, events)
            pending = order["status"] == PENDING
            return self._order_model(order, full=True)

        result = self._call(action)
        if pending:
            self._note_watcher(result.order_id)
        return result

    def _note_watcher(self, order_id: int | None) -> None:
        """Warn once per broker (one per Client) that resting orders need a paper engine."""
        with self._lock:
            if self._resting_warned:
                return
            self._resting_warned = True
        _log.warning(RESTING_ORDER_MESSAGE, order_id=order_id)

    def _listed_fund(self, fund_id: int) -> Fund:
        """The fund's live fund-list row; its rules decide when the order fills."""
        try:
            fund = self._fund_map().get(fund_id)
        except Exception as exc:
            _log.warning("paper_fund_list_failed", error=type(exc).__name__)
            raise InvalidOrder(
                "Could not read the fund list, so the fund order cannot be placed. Try again later."
            ) from None
        if fund is None:
            raise InvalidOrder(f"Fund {fund_id} is not in the fund list.")
        return fund

    def amend_fund_order(self, order_id: int) -> bool:
        """Fund orders cannot be amended in paper trading."""
        raise InvalidOrder(FUND_AMEND_MESSAGE)

    # ------------------------------------------------------------------
    # Account reads (live models, paper data)
    # ------------------------------------------------------------------

    def portfolio(self, market_id: int | None = None) -> PortfolioSummary:
        """Cash, holdings value and P&L of the paper account."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> PortfolioSummary:
            mid = self._market(market_id)
            rows = self._position_rows(mid)
            holdings = sum(p.market_value for p in rows)
            cost = sum(p.total_value for p in rows)
            unrealized = holdings - cost
            realized = float(self._state["realized_pnl"])
            return PortfolioSummary(
                market_id=mid,
                total_cash=_money(self._state["cash"]),
                total_stocks=_money(holdings),
                total_balance=_money(self._state["cash"] + holdings),
                realized_profit=_money(realized),
                unrealized_profit=_money(unrealized),
                profit_or_loss=_money(realized + unrealized),
                unrealized_profit_pct=round(unrealized / cost * 100, 4) if cost else 0.0,
                currency=CURRENCY,
            )

        return self._call(action, wants=_held_symbols)

    def positions(self, market_id: int | None = None) -> list[Position]:
        """Paper holdings valued at the latest price (fund holdings included on market 1)."""
        return self._call(
            lambda now, events: self._position_rows(self._market(market_id)), wants=_held_symbols
        )

    def fund_positions(self, market_id: int | None = None) -> list[FundPosition]:
        """Paper fund holdings valued at the latest fund-list price."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> list[FundPosition]:
            if self._market(market_id) != FUND_MARKET_ID:
                return []
            return self._fund_rows()

        return self._call(action)

    def buying_power(self, symbol: str, market_id: int | None = None) -> BuyingPower:
        """Free paper cash (reserved cash excluded) and the shares held of ``symbol``."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> BuyingPower:
            _, stock_id = self._resolve(symbol, market_id)
            free = _money(self._free_cash())
            held = self._state["positions"].get(str(stock_id), {}).get("quantity", 0)
            return BuyingPower(
                profile_id=PAPER_PROFILE_ID,
                profile_name="Paper",
                buying_power=free,
                buying_power_str=f"{free:,.2f}",
                certificates_quantity_held=int(held),
            )

        return self._call(action)

    def list_orders(self, market_id: int | None = None) -> list[dict[str, Any]]:
        """Open and today's paper orders, as rows shaped like ``Client.list_orders``."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> list[dict[str, Any]]:
            mid = self._market(market_id)
            rows = [self._order_row(o) for o in self._sorted_orders() if o["market_id"] == mid]
            return rows

        return self._call(action)

    def get_order(self, order_id: int) -> Order:
        """One paper order, from the account or its history."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> Order:
            order = self._state["orders"].get(str(order_id))
            if order is None:
                order = self._history_orders().get(order_id)
            if order is None:
                raise NotFound(f"Paper order {order_id} not found.", status_code=404)
            return self._order_model(order, full=True)

        return self._call(action)

    def order_history(self, market_id: int | None = None) -> list[OrderHistoryEntry]:
        """Finished paper orders of the last 90 days, newest first."""

        def action(now: datetime, events: list[dict[str, str | None]]) -> list[OrderHistoryEntry]:
            mid = self._market(market_id)
            orders = sorted(
                (o for o in self._history_orders().values() if o["market_id"] == mid),
                key=lambda o: (o.get("updated_at") or "", -o["order_id"]),
                reverse=True,
            )
            return [self._history_entry(o) for o in orders]

        return self._call(action)

    # ------------------------------------------------------------------
    # Streaming and reset
    # ------------------------------------------------------------------

    def subscribe(
        self,
        on_update: Callable[[OrderUpdate], None],
        on_error: Callable[[Exception], None] | None = None,
    ) -> Subscription:
        """Register an order callback; open orders are sent first as ADD (like live)."""
        sub = Subscription(
            stream_type="ActiveOrders",
            item=f"po{PAPER_PROFILE_ID}",
            on_update=on_update,
            on_error=on_error,
            _ls_subscription=_PaperHandle(),
        )
        with self._lock, self._store.locked():
            self._reload()
            self._listeners.append(sub)
            snapshot = [
                self._event(o, "ADD") for o in self._sorted_orders() if o["status"] in _ACTIVE
            ]
        self._dispatch(snapshot, only=sub)
        return sub

    def unsubscribe(self, subscription: Subscription) -> bool:
        """Remove a paper subscription. False if it is not one of ours."""
        with self._lock:
            for index, sub in enumerate(self._listeners):
                if sub is subscription:
                    del self._listeners[index]
                    if isinstance(sub._ls_subscription, _PaperHandle):
                        sub._ls_subscription.active = False
                    return True
        return False

    def reset(self, cash: float) -> PortfolioSummary:
        """Back up ``state.json``, start a fresh account and log a reset line."""
        if isinstance(cash, bool) or not math.isfinite(cash) or cash <= 0:
            raise ValueError("cash must be a positive number.")
        with self._lock, self._store.locked():
            now = self._clock()
            self._reload()
            backup = self._store.backup(now)
            next_id = int(self._state.get("next_order_id", -1))
            self._state = self._fresh_state(float(cash), next_order_id=next_id, now=now)
            self._store.save(self._state)
            self._dirty = False
            self._prices.clear()
            self._funds_cache = None
            self._store.append_history(
                {
                    "time": _iso(now),
                    "event": "reset",
                    "cash": float(cash),
                    "backup": str(backup) if backup is not None else None,
                },
                now,
            )
        return self.portfolio()

    # ------------------------------------------------------------------
    # Call wrapper: fetch prices, then lock, reload, sync, act, save;
    # push events after the lock
    # ------------------------------------------------------------------

    def _call(
        self,
        action: Callable[[datetime, list[dict[str, str | None]]], _T],
        *,
        check_resting: bool = True,
        wants: Callable[[dict[str, Any]], Iterable[PriceKey]] | None = None,
    ) -> _T:
        # Prices are fetched first, never under the lock: a slow feed must not
        # block other programs using this account. Under the lock only these
        # fetched prices are used; whatever changed in between is taken from the
        # reloaded state (an order filled elsewhere is not filled again).
        fetched = self._fetch_prices(self._price_keys(check_resting, wants))
        events: list[dict[str, str | None]] = []
        try:
            # Thread lock first, then the file lock: other programs may use this account.
            with self._lock, self._store.locked():
                now = self._clock()
                self._reload()
                self._finished = []
                self._fetched = fetched
                try:
                    self._sync(now, events, check_resting=check_resting)
                    return action(now, events)
                finally:
                    self._fetched = {}
                    if self._dirty:
                        self._store.save(self._state)
                        self._dirty = False
        finally:
            self._dispatch(events)

    def _price_keys(
        self,
        check_resting: bool,
        wants: Callable[[dict[str, Any]], Iterable[PriceKey]] | None,
    ) -> set[PriceKey]:
        """Symbols a call needs prices for, read from ``state.json`` (no network)."""
        if not check_resting and wants is None:
            return set()
        loaded = self._store.load()
        state = loaded if loaded is not None else self._state
        keys: set[PriceKey] = set()
        if check_resting:
            resting = {
                (str(o["symbol"]), int(o["market_id"]))
                for o in state.get("orders", {}).values()
                if o.get("kind") == "stock" and o.get("status") == OPEN
            }
            if resting and self._session.is_open(self._clock()):
                keys |= resting
        if wants is not None:
            keys |= set(wants(state))
        return keys

    def _fetch_prices(self, keys: set[PriceKey]) -> dict[PriceKey, LivePrice]:
        """Current prices for ``keys``, fetched together (2 s cache); call outside the lock."""
        if not keys:
            return {}
        stamp = self._monotonic()
        out: dict[PriceKey, LivePrice] = {}
        missing: list[PriceKey] = []
        for key in sorted(keys):
            cached = self._prices.get(key)
            if cached is not None and 0 <= stamp - cached[0] < QUOTE_CACHE_SECONDS:
                out[key] = cached[1]
            else:
                missing.append(key)
        if missing:
            try:
                fetched = self._live_prices_fn(missing)
            except Exception as exc:
                _log.warning("paper_price_failed", symbols=missing, error=type(exc).__name__)
                fetched = {}
            for key in missing:
                price = fetched.get(key)
                if price is None:
                    continue
                self._prices[key] = (stamp, price)
                out[key] = price
                if price.last > 0:
                    self._last_known[key] = price.last
        return out

    def _reload(self) -> None:
        """Replace the in-memory state with ``state.json`` (call under the file lock).

        Another program may have changed the account since the last call. If the
        file is gone or unreadable, the in-memory copy is kept and written back.
        """
        loaded = self._store.load()
        if loaded is None:
            self._dirty = True
            return
        self._state = loaded
        self._dirty = False

    def _sync(
        self, now: datetime, events: list[dict[str, str | None]], *, check_resting: bool = True
    ) -> None:
        self._drop_old_orders(now)
        self._backfill_names()
        self._expire_orders(now, events)
        if check_resting:
            self._fill_resting(now, events)
        self._execute_funds(now, events)

    def _name_for(self, symbol: str, market_id: int) -> str | None:
        """Company name from the symbol cache (no network call), or None."""
        if self._name_for_fn is None:
            return None
        try:
            return self._name_for_fn(symbol, market_id)
        except Exception as exc:
            _log.debug("paper_name_lookup_failed", symbol=symbol, error=type(exc).__name__)
            return None

    def _backfill_names(self) -> None:
        """Give held stock positions saved without a name the cached company name."""
        for pos in self._state["positions"].values():
            if pos.get("name"):
                continue
            name = self._name_for(str(pos["symbol"]), int(pos["market_id"]))
            if name:
                pos["name"] = name
                self._dirty = True

    def _drop_old_orders(self, now: datetime) -> None:
        """Finished orders from earlier days live only in history.jsonl."""
        today = now.astimezone(CAIRO_TZ).date()
        orders: dict[str, Any] = self._state["orders"]
        for key, order in list(orders.items()):
            if order["status"] in _ACTIVE:
                continue
            updated = _parse(order.get("updated_at"))
            if updated is None or updated.astimezone(CAIRO_TZ).date() < today:
                del orders[key]
                self._dirty = True

    def _expire_orders(self, now: datetime, events: list[dict[str, str | None]]) -> None:
        for order in self._sorted_orders():
            if order["kind"] != "stock" or order["status"] != OPEN:
                continue
            if self._session.session_ended(self._last_session_day(order), now):
                self._finish(order, EXPIRED, now, events, history_event="expiry")

    def _fill_resting(self, now: datetime, events: list[dict[str, str | None]]) -> None:
        resting = [o for o in self._sorted_orders() if o["kind"] == "stock" and o["status"] == OPEN]
        if not resting or not self._session.is_open(now):
            return
        for order in resting:
            quote = self._price(order["symbol"], order["market_id"])
            if quote is None:
                continue  # no price fetched for it this call (e.g. placed in between)
            last = quote.last
            if last > 0 and self._crosses(order, last):
                self._fill_stock(order, float(order["price"]), now, events)

    def _execute_funds(self, now: datetime, events: list[dict[str, str | None]]) -> None:
        due = [
            o
            for o in self._sorted_orders()
            if o["kind"] == "fund" and o["status"] == PENDING and _fund_order_due(o, now)
        ]
        if not due:
            return
        try:
            funds = self._fund_map()
        except Exception as exc:
            _log.warning("paper_fund_list_failed", error=type(exc).__name__)
            return
        for order in due:
            fund = funds.get(order["fund_id"])
            price = fund.nav if fund is not None else None
            if price is None or price <= 0:
                _log.warning("paper_fund_price_missing", fund_id=order["fund_id"])
                continue
            if fund is not None and fund.name:
                order["name"] = fund.name
            self._execute_fund(order, float(price), now, events)

    # ------------------------------------------------------------------
    # Stock order internals
    # ------------------------------------------------------------------

    def _place_stock(
        self,
        symbol: str,
        qty: int,
        operation: OperationType,
        limit: float | None,
        expire: str,
        expire_date: datetime | None,
        now: datetime,
        events: list[dict[str, str | None]],
    ) -> dict[str, Any]:
        if qty <= 0:
            raise InvalidOrder(f"qty must be a positive integer, got {qty}")
        if expire == "gtd" and expire_date is None and limit is not None:
            raise InvalidOrder("expire_date is required when expire='gtd'")
        if limit is not None and (not math.isfinite(limit) or limit <= 0):
            raise InvalidOrder(f"Limit price must be a positive number, got {limit}")
        ticker = symbol.strip().upper()
        market_id, stock_id = self._resolve(ticker, None)
        if not self._session.is_open(now):
            raise OrderRejected(MARKET_CLOSED_MESSAGE)
        quote = self._price(ticker, market_id)
        if quote is None:
            raise OrderRejected(NO_PRICE_MESSAGE.format(symbol=ticker))
        last = quote.last
        if last <= 0:
            raise OrderRejected(f"{ticker} has no last price, so the paper order cannot be priced.")
        if limit is not None:
            self._check_band(ticker, limit, quote)
        side = "buy" if operation == OperationType.BUY else "sell"
        is_market = limit is None
        price = last if is_market else float(limit or 0)
        reserved_cash = 0.0
        if side == "buy":
            reserved_cash = self._buy_need(qty, price)
            free = self._free_cash()
            if reserved_cash > free + _EPSILON:
                raise InsufficientFunds(self._cash_message(reserved_cash, free))
        else:
            free_shares = self._free_shares(stock_id)
            if qty > free_shares:
                raise InvalidOrder(
                    f"Not enough shares: selling {qty} {ticker}, available {free_shares}."
                )
        is_gtd = expire == "gtd" and not is_market
        order = self._new_order(
            kind="stock",
            side=side,
            operation=operation,
            quantity=qty,
            price=None if is_market else price,
            is_market=is_market,
            market_id=market_id,
            stock_id=stock_id,
            fund_id=None,
            symbol=ticker,
            name=quote.name or self._name_for(ticker, market_id),
            expire="gtd" if is_gtd else "day",
            expire_date=expire_date if is_gtd else None,
            status=OPEN,
            reserved_cash=reserved_cash,
            now=now,
        )
        events.append(self._event(order, "ADD"))
        if is_market:
            self._fill_stock(order, last, now, events)
        elif self._crosses(order, last):
            self._fill_stock(order, price, now, events)
        return order

    def _fill_stock(
        self,
        order: dict[str, Any],
        price: float,
        now: datetime,
        events: list[dict[str, str | None]],
    ) -> None:
        qty = int(order["quantity"])
        value = qty * price
        fee = self._fees.fee(value)
        positions: dict[str, Any] = self._state["positions"]
        key = str(order["stock_id"])
        if order["side"] == "buy":
            self._state["cash"] = _money(self._state["cash"] - value - fee)
            pos = positions.setdefault(
                key,
                {
                    "stock_id": order["stock_id"],
                    "market_id": order["market_id"],
                    "symbol": order["symbol"],
                    "name": order.get("name")
                    or self._name_for(order["symbol"], order["market_id"]),
                    "quantity": 0,
                    "average_cost": 0.0,
                    "realized_pnl": 0.0,
                },
            )
            self._add_to_position(pos, qty, value, fee)
        else:
            self._state["cash"] = _money(self._state["cash"] + value - fee)
            self._reduce_position(positions, key, qty, value, fee)
        order["filled_quantity"] = qty
        order["average_price"] = price
        order["fees"] = fee
        order["reserved_cash"] = 0.0
        self._finish(order, FILLED, now, events, history_event="fill", extra={"value": value})

    def _crosses(self, order: dict[str, Any], last: float) -> bool:
        if order["is_market"] or order["price"] is None or last <= 0:
            return False
        if order["side"] == "buy":
            return float(order["price"]) >= last
        return float(order["price"]) <= last

    def _check_band(self, symbol: str, price: float, quote: LivePrice) -> None:
        # Today's band from the stream (m_MinPrice / m_MaxPrice); 0 means unknown.
        if quote.min_price > 0 and price < quote.min_price:
            raise InvalidOrder(
                f"Limit price {price} EGP is below the minimum allowed "
                f"price {quote.min_price} EGP for {symbol}."
            )
        if quote.max_price > 0 and price > quote.max_price:
            raise InvalidOrder(
                f"Limit price {price} EGP exceeds the maximum allowed "
                f"price {quote.max_price} EGP for {symbol}."
            )

    def _buy_need(self, qty: int, price: float) -> float:
        value = qty * price
        return _money(value + self._fees.fee(value))

    def _last_session_day(self, order: dict[str, Any]) -> date:
        """DAY orders end with the session they were placed in; GTD on expire_date."""
        if order.get("expire") == "gtd":
            end = _parse(order.get("expire_date"))
            if end is not None:
                return end.astimezone(CAIRO_TZ).date()
        placed = _parse(order["placed_at"])
        return (placed or self._clock()).astimezone(CAIRO_TZ).date()

    # ------------------------------------------------------------------
    # Fund order internals
    # ------------------------------------------------------------------

    def _execute_fund(
        self,
        order: dict[str, Any],
        price: float,
        now: datetime,
        events: list[dict[str, str | None]],
    ) -> None:
        rules = self._fund_rules
        funds: dict[str, Any] = self._state["fund_positions"]
        key = str(order["fund_id"])
        requested = int(order["quantity"])
        if order["side"] == "buy":
            reserved = float(order["reserved_cash"])
            units = rules.units_to_buy(requested, price, reserved)
            if units == 0:
                order["reserved_cash"] = 0.0
                order["reject_reason"] = REJECTED_PRICE_REASON
                self._finish(
                    order, REJECTED, now, events, history_event="reject", extra={"price": price}
                )
                return
            cost, fee = rules.subscription_cost(units, price)
            self._state["cash"] = _money(self._state["cash"] - cost)
            pos = funds.setdefault(
                key,
                {
                    "fund_id": order["fund_id"],
                    "name": order.get("name"),
                    "quantity": 0,
                    "average_cost": 0.0,
                    "realized_pnl": 0.0,
                },
            )
            if order.get("name"):
                pos["name"] = order["name"]
            self._add_to_position(pos, units, units * price, fee)
            released = _money(reserved - cost)
            status = FILLED if units == requested else PARTIALLY_FILLED
            extra: dict[str, Any] = {"value": units * price, "released": released}
        else:
            units = requested
            proceeds, fee = rules.redemption_proceeds(units, price)
            self._state["cash"] = _money(self._state["cash"] + proceeds)
            self._reduce_position(funds, key, units, units * price, fee)
            status = FILLED
            extra = {"value": units * price}
        order["filled_quantity"] = units
        order["average_price"] = price
        order["fees"] = fee
        order["reserved_cash"] = 0.0
        self._finish(order, status, now, events, history_event="fill", extra=extra)

    def _fund_name(self, fund_id: int) -> str | None:
        held = self._state["fund_positions"].get(str(fund_id))
        if held is not None:
            name = held.get("name")
            return name if isinstance(name, str) else None
        return None

    # ------------------------------------------------------------------
    # Positions and cash
    # ------------------------------------------------------------------

    def _add_to_position(self, pos: dict[str, Any], qty: int, value: float, fee: float) -> None:
        old_qty = int(pos["quantity"])
        basis = old_qty * float(pos["average_cost"]) + value
        if INCLUDE_FEES_IN_AVG_COST:
            basis += fee
        else:
            pos["realized_pnl"] = _money(float(pos["realized_pnl"]) - fee)
            self._state["realized_pnl"] = _money(float(self._state["realized_pnl"]) - fee)
        pos["quantity"] = old_qty + qty
        pos["average_cost"] = round(basis / pos["quantity"], 6)

    def _reduce_position(
        self, positions: dict[str, Any], key: str, qty: int, value: float, fee: float
    ) -> None:
        pos = positions[key]
        realized = value - fee - qty * float(pos["average_cost"])
        pos["realized_pnl"] = _money(float(pos["realized_pnl"]) + realized)
        self._state["realized_pnl"] = _money(float(self._state["realized_pnl"]) + realized)
        pos["quantity"] = int(pos["quantity"]) - qty
        if pos["quantity"] <= 0:
            del positions[key]

    def _active_orders(self) -> list[dict[str, Any]]:
        return [o for o in self._state["orders"].values() if o["status"] in _ACTIVE]

    def _free_cash(self, exclude: int | None = None) -> float:
        reserved = sum(
            float(o.get("reserved_cash") or 0.0)
            for o in self._active_orders()
            if o["side"] == "buy" and o["order_id"] != exclude
        )
        return float(self._state["cash"]) - reserved

    def _free_shares(self, stock_id: int, exclude: int | None = None) -> int:
        held = int(self._state["positions"].get(str(stock_id), {}).get("quantity", 0))
        return held - self._reserved_units("stock", stock_id, exclude)

    def _free_fund_units(self, fund_id: int) -> int:
        held = int(self._state["fund_positions"].get(str(fund_id), {}).get("quantity", 0))
        return held - self._reserved_units("fund", fund_id, None)

    def _reserved_units(self, kind: str, security_id: int, exclude: int | None) -> int:
        id_key = "stock_id" if kind == "stock" else "fund_id"
        return sum(
            int(o["quantity"])
            for o in self._active_orders()
            if o["kind"] == kind
            and o["side"] == "sell"
            and o[id_key] == security_id
            and o["order_id"] != exclude
        )

    def _cash_message(self, need: float, free: float) -> str:
        return (
            f"Not enough paper cash: the order needs {need:,.2f} EGP including fees, "
            f"available {max(free, 0.0):,.2f} EGP."
        )

    # ------------------------------------------------------------------
    # Prices
    # ------------------------------------------------------------------

    def _price(self, symbol: str, market_id: int) -> LivePrice | None:
        """The price fetched before the lock for this call; None if it has none."""
        return self._fetched.get((symbol, market_id))

    def _fund_map(self) -> dict[int, Fund]:
        """Live fund list keyed by fund ID, cached for 2 seconds."""
        stamp = self._monotonic()
        cached = self._funds_cache
        if cached is not None and 0 <= stamp - cached[0] < QUOTE_CACHE_SECONDS:
            return cached[1]
        funds = {f.fund_id: f for f in self._list_funds() if f.fund_id is not None}
        self._funds_cache = (stamp, funds)
        return funds

    # ------------------------------------------------------------------
    # Live-model builders
    # ------------------------------------------------------------------

    def _market(self, market_id: int | None) -> int:
        return market_id if market_id is not None else self._default_market_id

    def _position_rows(self, market_id: int) -> list[Position]:
        rows: list[Position] = []
        for pos in self._state["positions"].values():
            if pos["market_id"] != market_id:
                continue
            price = self._stock_price(pos)
            reserved = self._reserved_units("stock", pos["stock_id"], None)
            rows.append(
                Position(
                    stock_id=pos["stock_id"],
                    symbol=pos["symbol"],
                    name=pos.get("name"),
                    currency=CURRENCY,
                    is_fund=False,
                    **self._figures(pos, price, reserved),
                )
            )
        if market_id == FUND_MARKET_ID:
            for fund in self._fund_rows():
                rows.append(
                    Position(
                        stock_id=fund.fund_id,
                        symbol=fund.symbol,
                        name=fund.name,
                        quantity=fund.quantity,
                        qty_valid_for_sale=fund.qty_valid_for_sale,
                        average_price=fund.average_price,
                        market_price=fund.market_price,
                        market_value=fund.market_value,
                        total_value=fund.total_value,
                        unrealized_pnl=fund.unrealized_pnl,
                        unrealized_pnl_pct=fund.unrealized_pnl_pct,
                        realized_pnl=fund.realized_pnl,
                        profit_or_loss=fund.profit_or_loss,
                        currency=CURRENCY,
                        is_fund=True,
                    )
                )
        return rows

    def _fund_rows(self) -> list[FundPosition]:
        holdings = list(self._state["fund_positions"].values())
        if not holdings:
            return []
        try:
            funds = self._fund_map()
        except Exception as exc:
            _log.warning("paper_fund_list_failed", error=type(exc).__name__)
            funds = {}
        rows: list[FundPosition] = []
        for pos in holdings:
            fund = funds.get(pos["fund_id"])
            nav = fund.nav if fund is not None else None
            price = float(nav) if nav else float(pos["average_cost"])
            figures = self._figures(pos, price, self._reserved_units("fund", pos["fund_id"], None))
            rows.append(
                FundPosition(
                    fund_id=pos["fund_id"],
                    name=pos.get("name") or (fund.name if fund is not None else None),
                    fund_type=fund.fund_type if fund is not None else None,
                    currency=CURRENCY,
                    **figures,
                )
            )
        return rows

    def _stock_price(self, pos: dict[str, Any]) -> float:
        """Fetched price; else the last one seen in this program; else the average cost."""
        key = (pos["symbol"], pos["market_id"])
        quote = self._price(*key)
        last = quote.last if quote is not None else self._last_known.get(key, 0.0)
        return last if last > 0 else float(pos["average_cost"])

    def _figures(self, pos: dict[str, Any], price: float, reserved: int) -> dict[str, Any]:
        qty = int(pos["quantity"])
        cost = qty * float(pos["average_cost"])
        value = qty * price
        unrealized = value - cost
        realized = float(pos["realized_pnl"])
        return {
            "quantity": qty,
            "qty_valid_for_sale": max(qty - reserved, 0),
            "average_price": float(pos["average_cost"]),
            "market_price": price,
            "market_value": _money(value),
            "total_value": _money(cost),
            "unrealized_pnl": _money(unrealized),
            "unrealized_pnl_pct": round(unrealized / cost * 100, 4) if cost else 0.0,
            "realized_pnl": realized,
            "profit_or_loss": _money(realized + unrealized),
        }

    def _order_model(self, order: dict[str, Any], *, full: bool) -> Order:
        """Same shape as live: the placement stub, or the stub plus status fields."""
        fields: dict[str, Any] = {
            "order_id": order["order_id"],
            "operation_type": OperationType(order["operation"]).name,
            "quantity": order["quantity"],
            "price": order["price"],
        }
        if order["kind"] == "fund":
            fields["fund_id"] = order["fund_id"]
        else:
            fields["stock_id"] = order["stock_id"]
            fields["is_market_price"] = order["is_market"]
        if full:
            fields.update(
                market_id=order["market_id"],
                profile_id=PAPER_PROFILE_ID,
                filled_quantity=order["filled_quantity"],
                symbol=order.get("symbol"),
                status_text=order["status"],
                expire_date=_parse(order.get("expire_date")),
                average_price=order.get("average_price"),
            )
        return Order(**fields)

    def _order_row(self, order: dict[str, Any]) -> dict[str, Any]:
        return {
            "OrderId": order["order_id"],
            "StockId": order["stock_id"] if order["kind"] == "stock" else order["fund_id"],
            "ProfileId": PAPER_PROFILE_ID,
            "MarketId": order["market_id"],
            "Quantity": order["quantity"],
            "Price": order["price"],
            "Status": order["status"],
            "ExecutedQty": order["filled_quantity"],
            "Average": order.get("average_price"),
            "ReuterId": order.get("symbol"),
            "OrderTypeName": _side_name(order),
            "OrderDate": order["placed_at"],
        }

    def _history_entry(self, order: dict[str, Any]) -> OrderHistoryEntry:
        filled = int(order.get("filled_quantity") or 0)
        average = order.get("average_price")
        if order["kind"] == "fund":
            order_type = "Fund"
        else:
            order_type = "Market" if order["is_market"] else "Limit"
        return OrderHistoryEntry(
            stock_id=order["stock_id"] if order["kind"] == "stock" else order["fund_id"],
            order_id=order["order_id"],
            order_type_id=int(order["operation"]),
            quantity=order["quantity"],
            price=order["price"],
            average=average,
            order_amount=_money(filled * float(average)) if average is not None else 0.0,
            stock_name=order.get("name"),
            short_name=order.get("symbol"),
            order_type=order_type,
            transaction_type=_side_name(order),
            placed_by="Paper",
            reuter_id=order.get("symbol"),
            currency_short_name=CURRENCY,
            status=order["status"],
            reject_reason=order.get("reject_reason"),
            order_date=_parse(order["placed_at"]),
            is_rejected=order["status"] == REJECTED,
            is_market_price=order["is_market"],
            show_price=not order["is_market"],
        )

    def _event(self, order: dict[str, Any], command: str) -> dict[str, str | None]:
        filled = int(order.get("filled_quantity") or 0)
        remaining = int(order["quantity"]) - filled if order["status"] in _ACTIVE else 0
        security = order["stock_id"] if order["kind"] == "stock" else order["fund_id"]
        average = order.get("average_price")
        return {
            "command": command,
            "key": str(order["order_id"]),
            "m_SymbolID": str(security),
            "m_OrderNumber": str(order["order_id"]),
            "m_OrderDate": order["placed_at"],
            "m_OrderPrice": str(order["price"] or 0),
            "m_OrderType": str(order["operation"]),
            "m_OrderTypeUI": _side_name(order),
            "m_OrderQuantity": str(order["quantity"]),
            "m_OrderExecQuantity": str(filled),
            "m_OrderRemainingQuantity": str(remaining),
            "m_OrderAvgPrice": str(average) if average is not None else None,
            "m_OrderStatus": None,
            "m_OrderStatusUI": order["status"],
            "m_OrderFixStatus": None,
            "m_ExpireDate": order.get("expire_date"),
            "m_IsOrderLocked": None,
            "m_MarketID": str(order["market_id"]),
            "m_ClientAccProfileID": str(PAPER_PROFILE_ID),
        }

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _fresh_state(cash: float, *, next_order_id: int, now: datetime) -> dict[str, Any]:
        return {
            "version": STATE_VERSION,
            "created_at": _iso(now),
            "initial_cash": _money(cash),
            "cash": _money(cash),
            "realized_pnl": 0.0,
            "next_order_id": min(next_order_id, -1),
            "positions": {},
            "fund_positions": {},
            "orders": {},
        }

    def _new_order(
        self,
        *,
        kind: str,
        side: str,
        operation: OperationType,
        quantity: int,
        price: float | None,
        is_market: bool,
        market_id: int,
        stock_id: int | None,
        fund_id: int | None,
        symbol: str | None,
        name: str | None,
        expire: str,
        expire_date: datetime | None,
        status: str,
        reserved_cash: float,
        now: datetime,
    ) -> dict[str, Any]:
        order_id = int(self._state["next_order_id"])
        self._state["next_order_id"] = order_id - 1
        order: dict[str, Any] = {
            "order_id": order_id,
            "kind": kind,
            "side": side,
            "operation": int(operation),
            "quantity": quantity,
            "price": price,
            "is_market": is_market,
            "market_id": market_id,
            "stock_id": stock_id,
            "fund_id": fund_id,
            "symbol": symbol,
            "name": name,
            "expire": expire,
            "expire_date": _iso(expire_date) if expire_date is not None else None,
            "status": status,
            "filled_quantity": 0,
            "average_price": None,
            "fees": 0.0,
            "reserved_cash": reserved_cash,
            "reject_reason": None,
            "placed_at": _iso(now),
            "updated_at": _iso(now),
        }
        self._state["orders"][str(order_id)] = order
        self._dirty = True
        return order

    def _active_order(self, order_id: int, verb: str) -> dict[str, Any]:
        if order_id >= 0:
            raise InvalidOrder(
                f"Order {order_id} is not a paper order. Paper order IDs are negative; "
                "real orders cannot be changed while paper trading is on."
            )
        order: dict[str, Any] | None = self._state["orders"].get(str(order_id))
        # Active orders always live in state.json; older finished ones only in history.
        known = order if order is not None else self._history_orders().get(order_id)
        if known is None:
            raise InvalidOrder(f"Paper order {order_id} not found.")
        if order is None or known["status"] not in _ACTIVE:
            raise InvalidOrder(
                f"Paper order {order_id} is already {known['status'].lower()} and cannot be {verb}."
            )
        return order

    def _finish(
        self,
        order: dict[str, Any],
        status: str,
        now: datetime,
        events: list[dict[str, str | None]],
        *,
        history_event: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        order["status"] = status
        order["updated_at"] = _iso(now)
        if status in (CANCELLED, EXPIRED, REJECTED):
            order["reserved_cash"] = 0.0
        self._dirty = True
        line: dict[str, Any] = {
            "time": _iso(now),
            "event": history_event,
            "order": dict(order),
            "fees": order.get("fees", 0.0),
            "cash_after": self._state["cash"],
        }
        if extra:
            line.update(extra)
        self._store.append_history(line, now)
        self._finished.append(line)
        events.append(self._event(order, "UPDATE"))

    def _sorted_orders(self) -> list[dict[str, Any]]:
        # Paper IDs count down from -1, so the oldest order has the highest ID.
        return sorted(self._state["orders"].values(), key=lambda o: -int(o["order_id"]))

    def _history_orders(self) -> dict[int, dict[str, Any]]:
        latest: dict[int, dict[str, Any]] = {}
        for entry in self._store.read_history():
            order = entry.get("order")
            if isinstance(order, dict) and isinstance(order.get("order_id"), int):
                latest[order["order_id"]] = order
        return latest

    def _dispatch(
        self, events: list[dict[str, str | None]], only: Subscription | None = None
    ) -> None:
        if not events:
            return
        with self._lock:
            listeners = [only] if only is not None else list(self._listeners)
        for raw in events:
            for sub in listeners:
                try:
                    sub.on_update(OrderUpdate(dict(raw)))
                except Exception as exc:
                    _log.error("paper_order_callback_error", error=str(exc))
                    if sub.on_error is not None:
                        try:
                            sub.on_error(exc)
                        except Exception:  # noqa: S110 - an error callback must not break others
                            pass
