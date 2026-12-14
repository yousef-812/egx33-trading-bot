# Market data

Younit covers the Egyptian Exchange (EGX) and NILEX. Prices are in EGP and times are Cairo time. Market data works on any computer: no enrollment is needed.

## Market hours

The market is open **Sunday to Thursday, 10:00 to 14:30 Cairo time**, except public holidays. Check it from code with:

```python
client.market_status()
```

## Which price to use

| You need | Use |
|---|---|
| The current price | `client.live_price(symbol)`: the first update from the live feed. It also has today's allowed price range (`min_price`, `max_price`), the best bid and ask and the previous close. `source` is `"stream"`, or `"rest"` if the feed did not answer in time (then the price may be the previous close). |
| The allowed price range and the trading flags | `client.quote(symbol)`. Its `last` can be the previous close during market hours; do not use it as the current price. |
| Past days | `client.historical_prices(...)`. The daily `open` is the previous day's close, not the first trade. |
| Today's real open and intraday candles | `client.today_open(symbol)` and `client.today_candles(symbol, minutes=...)`, built from the trade tape (see below). |

```python
price = client.live_price("COMI")
print(price.last, price.source, price.min_price, price.max_price)
```

On the streaming quote (`SymbolUpdate`), `open` is also the previous close, and `previous_close` is the previous session's close.

## Quotes: a snapshot

```python
quote = client.quote("COMI")
print(quote.last, quote.min_price, quote.max_price)
```

A quote is a one-off snapshot. **During market hours `quote().last` can be the previous close instead of the current price.** For the current price, use `live_price()` or streaming.

Quotes count toward the reads limit (200 per minute). Asking for a quote in a loop wastes the limit; see [rate limits](rate-limits.md).

## Streaming: live prices

Streaming pushes every change to you as it happens, and it does not count toward the API rate limits.

```python
def on_update(update):
    print(update)


sub = client.streaming.subscribe_quote("COMI", on_update=on_update)
# ... your program runs ...
client.streaming.unsubscribe(sub)
```

One connection carries many symbols: subscribe to each symbol you need, from the same `Client`. Example: `examples/16_streaming_quote.py`.

## Price history (candles)

```python
from datetime import date
from younit import ChartPeriod

candles = client.historical_prices(
    "COMI",
    period=ChartPeriod.DAY,
    date_from=str(date(2026, 1, 1)),
    date_to=str(date(2026, 11, 1)),
)
```

What to know about the candles:

- **`period` is the candle size** (one candle per day, week, month or year), not how far back to look. The dates you pass set the range.
- **Today's daily candle appears the next trading day.** For today, use `today_candles` (below).
- **The daily `open` is usually the previous day's close**, not the first trade of the day.
- **The daily `close` is the last trade of the day.** It is not always exactly the official EGX closing price.
- **Prices are adjusted for splits and bonus shares, not for dividends.**
- Price history is a heavy read: 20 per minute. Download once and keep the data, rather than asking again.

Example: `examples/03_historical_prices.py`.

## Intraday data: the trade tape

There is no intraday candle history from the API yet (it is planned). Today's candles are built from the **trade tape**: one event for every executed trade.

```python
candles = client.today_candles("HRHO", minutes=15)  # today's 15-minute candles
first = client.today_open("HRHO")                   # today's real open (first trade)
```

`today_candles` subscribes to the trade tape, collects the day's trades so far, then unsubscribes. Candles are OHLCV (open = first trade, close = last trade, volume = sum) with the candle start in Cairo time. `minutes` can be 1, 5, 15, 30, 60 (any divisor of 60) or a multiple of 60 up to 270. Before the open or on a holiday it returns an empty list.

For live trades, subscribe yourself:

```python
sub = client.streaming.subscribe_trades("HRHO", on_update=on_trade)
```

- When you subscribe, the server first **replays all of today's trades from the open**, then streams new trades live.
- The replay can arrive **out of order** and repeat trades: de-duplicate by key, then sort by time, then by ticket number.
- Each trade has price, volume, side, ticket and time. The time is `HHMMSS` in **UTC** with no date (`080000` is 10:00 Cairo in winter).
- Ticket numbers are exchange-wide, so gaps between them are normal.

Example: `examples/19_streaming_trades.py`.

## Stocks and markets

- `client.search_stocks("COM")` finds stocks by partial ticker.
- Symbols cover **EGX and NILEX**. The SDK finds the right market for each symbol; results include the market name.
- Lists such as top gainers and losers and trending stocks are available too; see the examples.

The full stock list is loaded once when a `Client` starts. That is one more reason to keep one `Client` open instead of creating new ones.

## Questions

[support@younit.io](mailto:support@younit.io)
