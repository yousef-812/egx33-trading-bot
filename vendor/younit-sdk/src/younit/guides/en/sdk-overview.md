# SDK overview

The Younit Python SDK on one page: the `Client`, its methods, the main models and the errors to catch. Younit trades on the Egyptian Exchange (EGX and NILEX), prices are in EGP and times are Cairo time.

## Install and connect

Install from the repository (see [Getting started](getting-started.md)). Put your Trading ID and API key in a `.env` file or your environment:

```
TRADING_ID=your-trading-id
API_KEY=your-api-key
```

Open one `Client` for your whole program, in a `with` block so it closes cleanly:

```python
from younit import Client

with Client() as client:
    quote = client.quote("COMI")
    print(quote.symbol, quote.last, quote.min_price, quote.max_price)
```

- `Client()` logs in at once. Credentials can also be passed: `Client(trading_id=..., api_key=...)`.
- Do not create a `Client` inside a loop: every new `Client` logs in again and uses up the login limit (see [Rate limits](rate-limits.md)).
- Tickers are found in EGX and NILEX, so `client.quote("HBCO")` works for a NILEX stock without a market ID. Methods that take `market_id` use 1 (EGX) by default; NILEX is 18.

## Methods

### Market data

| Method | What it does |
|---|---|
| `client.quote(symbol)` | Price snapshot: the allowed order price range and trading flags. Its `last` can be the previous close during market hours. `client.stock_info(symbol)` is the same. |
| `client.live_price(symbol, timeout=3.0)` | The current price from the live feed (`LivePrice`: `last`, `bid`, `ask`, `min_price`, `max_price`, `previous_close`, `source`). Falls back to `quote` (`source="rest"`) if the feed does not answer in time. |
| `client.historical_prices(symbol, period, date_from, date_to)` | OHLCV candles. `period` is the candle size (`ChartPeriod.DAY`, `WEEK`, `MONTH`, `YEAR`); dates are `"YYYY-MM-DD"`. Past days only; the daily `open` is the previous close. |
| `client.today_candles(symbol, minutes=1)` | Today's intraday OHLCV candles from the trade tape (Cairo time); `[]` before the open. |
| `client.today_open(symbol)` | Today's real opening price (the first trade), or `None`. |
| `client.list_stocks(market_id)` | Every security on a market. |
| `client.search_stocks(query)` | Stocks whose ticker symbol contains `query` (any letter case), in every market. |
| `client.list_by_class(*class_names)`, `client.list_otc()`, `client.list_same_day_eligible()` | Filters over `list_stocks()`. Each one reads the stock list again. |
| `client.trending_stocks(market_id)` | Trending stocks. |
| `client.get_top_movers(limit, market_id, timeout)` | Top gainers and losers from live prices. |
| `client.market_status(market_id, timeout)` | `"open"`, `"closed"`, `"unknown"` or `"unreachable"`. |
| `client.markets()` | The markets tickers are found in: `{1: "EGX", 18: "NILEX"}`. |
| `client.list_funds(market_id)`, `client.fund(fund_id)` | Mutual funds and their latest price (`nav`). |
| `client.fund_performance(fund_id, market_id, filter_type)` | A fund's price chart. |

More in [Market data](market-data.md).

### Account and portfolio

| Method | What it does |
|---|---|
| `client.account_info()` | Name, investor code and datafeed flags. |
| `client.portfolio(market_id)` | Cash, holdings value and profit or loss. |
| `client.positions(market_id)`, `client.position(symbol)` | Stock holdings. |
| `client.fund_positions(market_id)`, `client.fund_position(fund_id)` | Fund holdings. |
| `client.positions_split(market_id)` | `(stock_positions, fund_positions)`. |
| `client.buying_power(symbol)` | Buying power and the profile ID for a stock. |
| `client.list_orders(market_id=...)` | Open and recent orders, with their status. |
| `client.get_order(order_id)` | An order's quantity, price and expiry. It has no status; use `list_orders` for that. |
| `client.order_history()`, `client.fund_order_history()` | Closed, rejected and filled orders. |

### Stock orders

| Method | What it does |
|---|---|
| `client.buy(symbol, qty, limit=None)` | Buy. Without `limit` it is a market order. |
| `client.sell(symbol, qty, limit=None, settlement="t2")` | Sell. `settlement` is `"t2"` (normal), `"t1"` or `"t0"` (same day). |
| `client.buy_market(symbol, qty)`, `client.buy_limit(symbol, qty, price)` | Shortcuts for `buy`. |
| `client.sell_market(symbol, qty)`, `client.sell_limit(symbol, qty, price)` | Shortcuts for `sell`. |
| `client.place_order(symbol, qty, operation, limit, expire, expire_date)` | Full control. `expire` is `"day"` or `"gtd"` (with `expire_date`). |
| `client.amend_order(order_id, qty=..., price=...)` | Change quantity and/or price. |
| `client.cancel_order(order_id)` | Cancel an open order. |

Order methods return an `Order` with the real `order_id`. A limit price must be inside the stock's allowed range (`quote.min_price` to `quote.max_price`). Your first order enrolls this computer, with one Windows administrator prompt (see [Trading setup](trading-setup.md)). More in [Orders](orders.md).

### Fund orders

| Method | What it does |
|---|---|
| `client.buy_fund(fund_id, qty, price)` | Subscribe to a fund (`qty` in units, `price` in EGP per unit). |
| `client.sell_fund(fund_id, qty, price)` | Redeem fund units. |
| `client.cancel_fund_order(order_id)` | Cancel a pending fund order. |

Fund orders follow each fund's cut-off, order days and pricing. See [Funds](funds.md).

### Streaming (live data)

Each subscription calls your function for every update and returns a handle; pass it to `client.streaming.unsubscribe(handle)` when you are done.

| Method | What it delivers |
|---|---|
| `client.streaming.subscribe_quote(symbol, on_update, on_error)` | Live price updates (`SymbolUpdate`). |
| `client.streaming.subscribe_trades(symbol, on_update, on_error)` | The trade tape: one `TradeUpdate` per executed trade. The day's earlier trades arrive first, out of order. |
| `client.streaming.subscribe_orders(on_update, on_error)` | Your orders' status changes (`OrderUpdate`). |
| `client.streaming.subscribe_market(market_id, on_update, on_error)` | Market-wide figures and status (`MarketUpdate`). |
| `client.streaming.subscribe_index(index_id, on_update, on_error)` | An index (`IndexUpdate`). |

Callbacks run on a background thread. More in [Market data](market-data.md).

### Paper trading

Set `EFG_PAPER_TRADING=true` or use `Client(paper_trading=True)`: market data stays live, and orders, cash and positions are simulated on your computer. The same methods return the same models. `client.paper_trading` tells you which mode is on, and `client.paper_reset(cash)` starts a fresh paper account. See [Paper trading](paper-trading.md).

### Device

| Method | What it does |
|---|---|
| `client.enroll_device()` | Enroll this computer for trading (the first order does this for you). |
| `client.device_status()` | Local enrollment state and the security chip status. |

## Main models

| Model | Main fields |
|---|---|
| `Quote` | `symbol`, `name`, `last`, `min_price`, `max_price`, `is_intraday`, `is_tplus1`, `market_id`, `market_name` |
| `Order` | `order_id`, `stock_id`, `fund_id`, `operation_type`, `quantity`, `price`, `filled_quantity`, `is_market_price`, `expire_date`, `status_text` |
| `Position` | `symbol`, `quantity`, `qty_valid_for_sale`, `average_price`, `market_price`, `market_value`, `unrealized_pnl`, `unrealized_pnl_pct`, `realized_pnl` |
| `Fund` | `fund_id`, `name`, `fund_type`, `nav`, `currency`, `cut_off_time`, `subscription_days`, `redemption_days`, `minimum_subscription`, `can_invest` |
| `OrderUpdate` | `order_number`, `command`, `status_ui`, `quantity`, `executed_quantity`, `remaining_quantity`, `price`, `avg_price` |

`Order.status_text` is the status read right after placing the order (for example `"Accepted"`), or `"Placed; status unknown, check list_orders"` if it could not be read.

## Errors to catch

All SDK errors come from `younit.exceptions` and are also importable from `younit`.

| Error | When |
|---|---|
| `InvalidCredentials` | The Trading ID or API key is wrong, expired or revoked. API keys expire 7 days after you create them. |
| `RateLimited` | HTTP 429: too many requests. Wait at least 60 seconds; do not retry in a loop. |
| `InvalidOrder` | The order is invalid before it is sent: quantity, price, `expire`, a price outside the allowed range. |
| `OrderRejected` | The exchange refused the order. |
| `InsufficientFunds` | Not enough cash or units. Raised by paper trading; live orders without enough cash come back as `OrderRejected` or `APIError`. |
| `APIError` | Any other HTTP error (`status_code` and `response_body` hold the details). `RateLimited` is a kind of `APIError`. |

```python
from younit import Client, InvalidOrder, OrderRejected, RateLimited

with Client() as client:
    try:
        order = client.buy_limit("COMI", 10, 80.0)
        print(order.order_id, order.status_text)
    except InvalidOrder as exc:
        print("Fix the order:", exc)
    except OrderRejected as exc:
        print("Exchange refused:", exc)
    except RateLimited:
        print("Too many requests; wait 60 seconds")
```

More in [Errors and fixes](errors-and-fixes.md).

## Examples

All examples are in the [`examples/`](https://github.com/efg-hermes-younit/younit-python/tree/master/examples) folder:

- Market data: [01 quote](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/01_quote.py), [02 stock info](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/02_stock_info.py), [03 historical prices](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/03_historical_prices.py), [04 market movers](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/04_market_movers.py)
- Account: [06 portfolio](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/06_portfolio.py), [07 buying power](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/07_buying_power.py)
- Stock orders: [08 market buy](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/08_buy_order_market.py), [09 limit buy](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/09_buy_order_limit.py), [10 amend](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/10_amend_order.py), [11 cancel](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/11_cancel_order.py), [12 sell](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/12_sell_order.py)
- Funds: [05 funds](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/05_funds.py), [13 buy](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/13_buy_fund_order.py), [14 cancel](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/14_cancel_fund_order.py), [15 sell](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/15_sell_fund_order.py)
- Streaming: [16 live quotes](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/16_streaming_quote.py), [17 every tick](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/17_streaming_snapshot_history.py), [18 order updates](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/18_streaming_orders.py), [19 trade tape](https://github.com/efg-hermes-younit/younit-python/blob/master/examples/19_streaming_trades.py)

Examples 08 to 15 and 18 place real orders.
