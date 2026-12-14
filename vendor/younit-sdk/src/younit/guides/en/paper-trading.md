# Paper trading

Paper trading lets you run your code against real market data without sending a single real order. Orders, cash and positions are simulated on your computer with a paper account. The same `Client` calls return the same models as live, so your program and the examples run unchanged when you switch it on.

## Turn it on

In your environment or `.env` file:

```
EFG_PAPER_TRADING=true
EFG_PAPER_CASH=500000
```

Or in code:

```python
from younit import Client

client = Client(paper_trading=True)
print(client.paper_trading)  # True
```

At start the SDK logs: `PAPER TRADING: orders are simulated locally, no real orders are sent.`

`EFG_PAPER_CASH` (default 500,000 EGP) is the starting cash of a new paper account. Paper trading still needs your `TRADING_ID` and `API_KEY` for market data. It needs no enrollment of your computer and never uses the trading signature.

## What is real and what is simulated

| Real (live data) | Simulated (paper account) |
|---|---|
| Quotes, history, stock lists, movers, the fund list | `buy`, `sell`, `buy_market`, `buy_limit`, `sell_market`, `sell_limit`, `place_order` |
| Market status and market streaming | `amend_order`, `cancel_order` |
| `account_info` | `buy_fund`, `sell_fund`, `place_fund_order`, `cancel_fund_order` |
| | `portfolio`, `positions`, `position`, `positions_split`, `fund_positions`, `buying_power` |
| | `list_orders`, `get_order`, `order_history` |
| | `client.streaming.subscribe_orders` callbacks |

As a safety net, in paper mode the SDK refuses any request to the six order endpoints before it is signed or sent (`PaperTradingGuardError`). A bug can never send a real order.

Paper order IDs are negative (-1, -2, ...), so they never collide with real order IDs. Real orders cannot be changed while paper trading is on. The paper profile ID is -1.

## Paper trading vs simulation

- **Simulation** (`EFG_SIMULATION=true`): orders go to EFG's simulation server. It only checks that orders reach the server (signing, device, gateway). Fills are not realistic; do not use it to judge a strategy.
- **Paper trading** (`EFG_PAPER_TRADING=true`): no order leaves this computer. Real market data, Younit's own fill and fee rules. Real fills can differ (slippage, queue position, liquidity); treat results as a guide.
- You cannot turn on both; the SDK refuses to start.

## Stock orders

- **Market hours.** Orders are accepted Sunday to Thursday, 10:00 to 14:30 Cairo time. When the clock says open, the SDK confirms with the live market status (checked at most every 5 minutes) to catch holidays. "Trade at last" counts as closed. If the status cannot be read, the clock decides.
- **Price band.** A limit price must be within today's allowed range (the quote's minimum and maximum).
- **Cash and shares.** A buy needs enough free cash for the order value plus fees. A sell needs enough free shares. Open buy orders hold their cash and open sell orders hold their shares until they fill, are cancelled or expire.
- **Market orders** fill at once at the last price.
- **Limit orders** fill at once at the limit price if it is reachable (buy limit at or above the last price, sell limit at or below it). Otherwise they rest as "Open" and fill at the limit price when a later call or the paper engine sees the last price cross it (see below). When an order rests (or a fund order is "Pending"), the SDK logs this warning once per `Client`: "This order fills only while a paper engine is running: run `uv run younit-paper` (or `uv run python -m younit.paper`) in another terminal and leave it open, or use Claude Desktop with the Younit extension. Run only one engine per account."
- **No partial fills.** A stock order fills completely or not at all.
- **Settlement** (`t0`, `t1`, `t2`) is accepted and ignored.
- **Amend and cancel** work on open paper orders only. A filled, cancelled or expired order returns a clear error.

### Orders fill while something is watching them

Paper orders fill while something is watching them:

- your own program (every call that reaches the paper account checks it),
- Claude Desktop with the Younit extension (it runs the paper engine in the background while paper trading is on),
- or the paper engine in a terminal: `uv run younit-paper`.

If your antivirus blocks younit-paper, use `uv run python -m younit.paper` (same engine).

The paper engine follows live prices for every stock with an open paper order and fills a resting limit order at its limit price as soon as the price crosses it (only while the market is open). It also expires orders after the close and executes fund orders when they are due. Only one engine runs per account; a second one exits with "A paper engine is already running for this account". Stop it with Ctrl+C.

Every call that reaches the paper account (orders and the account reads above) first:

1. expires orders whose session has ended,
2. fills resting limit orders whose price was crossed (only while the market is open),
3. executes fund orders that are due.

If none of these is running, open orders are checked the next time you use the SDK, and a price that crossed in between is not caught: the order does not fill at that earlier price.

Several programs can use the same paper account at the same time, for example a script, the paper engine and Claude Desktop. They share the same cash, positions, orders and order IDs.

### DAY orders expire at the close

A DAY order is marked "Expired" on the first call after the close of the day it was placed, also after a restart on a later day. A GTD limit order rests until the close on its `expire_date`, then expires the same way.

## Fees

Stock fees apply to buys and sells:

| Order value | Fee |
|---|---|
| Under 2,000 EGP | 2 EGP flat |
| 2,000 EGP or more | 15 bps: 10 bps commission + 5 bps stamp duty |

The average cost of a position includes the buy fees (weighted average). Sell fees reduce the realized profit.

Fund fees are separate and are 0 by default.

## Fund orders

Each fund's rules come from its own row in the live fund list, the same way EFG Hermes handles real fund orders (Mutual Funds Training Material, Feb 2026):

- **Cut-off.** The fund's `cutOffTime` (Cairo time; 12:00 if missing). An order placed before the cut-off on one of the fund's order days counts for that day. Otherwise it counts for the fund's next order day.
- **Order days.** The fund's subscription days (`buy_fund`) and redemption days (`sell_fund`), from the fund list. For example the USD Fixed Income fund takes subscriptions Sunday to Thursday but redemptions only on Wednesday.
- **Price.** Money Market funds are priced backward: the order gets the previous day's price, which the fund list already shows. Before the cut-off on an order day the order fills at once; otherwise it fills on its order day. All other funds are priced forward: the order gets the end-of-day price of its order day, so it fills on the first call on the fund's next order day, at the fund-list price then.
- **Currency.** Only EGP funds work in paper trading. USD funds are refused: "USD funds are not supported in paper trading yet."
- **Holidays.** Public holidays are not handled: an order day is any weekday on which the fund accepts orders.

Fills happen only when your program calls the SDK, and buy as many whole units as the reserved cash covers after fees (up to the units you asked for). The rest is released.

- **Subscribe** (`buy_fund`): the order shows as "Pending" and reserves quantity x price plus fees. It is refused if there is not enough free cash. If the price rose so much that not even one unit fits, the order is "Rejected" and all the cash is released.
- **Redeem** (`sell_fund`): the units are reserved at once. When the order fills, the account receives units x price minus fees.
- **Cancel** a pending fund order with `cancel_fund_order` (or `cancel_order`); its reservation is released. Fund orders cannot be amended.
- Fund holdings show in `fund_positions` and `positions` (market 1), valued at the latest fund-list price. Pending orders show in `list_orders`, not in positions. Reserved cash is not part of `buying_power`.

## Order updates

`client.streaming.subscribe_orders(on_update=...)` works in paper mode without a stream connection. Every place, fill, amend, cancel, expiry and fund result is delivered to your callback as an `OrderUpdate`, the same model as live. On subscribe, open orders are sent first as "ADD". Callbacks run in the thread that made the call; keep them short.

## Reset

```python
client.paper_reset(cash=500_000)
```

This backs up `state.json` with a timestamp, starts a fresh account with the given cash and writes a "reset" line to the history. Order IDs keep counting down, so old IDs in the history stay unique.

## MCP server

With `EFG_PAPER_TRADING=true` the MCP server tells the AI that paper trading is on, and every order tool result includes `"paper": true`. The value cap and daily order limit still apply. With write tools enabled (`EFG_MCP_READONLY=false`) a `paper_reset` tool is available; it does nothing until it is called again with `confirm=True` after the user agreed.

## Files

The paper account is stored next to the SDK's device state:

- Windows: `%LOCALAPPDATA%\younit\paper\<trading_id>\`
- macOS and Linux: `~/.younit/paper/<trading_id>/`

| File | Contents |
|---|---|
| `state.json` | Cash, positions with average cost, open orders, next order ID |
| `history.jsonl` | One line per fill, cancel, expiry, rejection and reset (last 90 days) |
| `state-<timestamp>.json` | Backups made by `paper_reset` |
| `.lock` | Lock file that lets several programs use the account safely; leave it in place |
