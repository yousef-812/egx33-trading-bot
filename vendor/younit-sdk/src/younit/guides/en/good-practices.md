# Good practices for Younit scripts and algos

A few habits make your code faster, keep you far from the [rate limits](rate-limits.md), and avoid surprises with real money. Read this before you run anything in a loop.

## 1. Create one `Client` and keep it

Creating a `Client` does real work: it logs in and downloads the full stock list. After that, the same `Client` reuses its login and its stock list for every call.

```python
from younit import Client

with Client() as client:  # once, at the start
    for symbol in ["COMI", "ABUK", "HRHO"]:
        print(symbol, client.quote(symbol).last)
```

Do **not** create a `Client` inside a loop or inside a function that runs often:

```python
# Wrong: logs in and downloads the stock list on every pass,
# and soon hits the login limit (10 per minute).
while True:
    with Client() as client:
        client.quote("COMI")
```

If your program has several parts (a strategy, a dashboard, a logger), create the `Client` once and pass it to them.

## 2. The first order is slower than the rest

The first order in a program does a few one-time steps: it finds your trading profile and starts the security chip. Expect about 2 seconds for the first order and about 1 second for the next ones. On a computer that is not enrolled yet, the first order also enrolls it (see [trading setup](trading-setup.md)).

This is another reason to keep one `Client` alive: the one-time steps happen once per `Client`, not once per order.

## 3. Use streaming for live prices

Asking for a quote in a tight loop uses your read limit (200 per minute) quickly and still gives you older prices than streaming. For anything live, subscribe instead:

```python
def on_update(update):
    print(f"{update.symbol}: {update.last:.2f} EGP")


with Client() as client:
    client.streaming.subscribe_quote("COMI", on_update=on_update)
    input("Streaming. Press Enter to stop.\n")
```

Keep the callback short: it runs on a background thread.

## 4. Fetch slow-changing data once

The stock list, price history and order history change slowly and are the heaviest calls (20 per minute each). Fetch them once at the start, or once a day, and keep the result in memory or in a file. Do not ask again on every loop.

## 5. Pace your orders

The limit is 20 orders per minute and 4 per second, and amends and cancels count as orders. Build a pause into your order loop instead of relying on the limit to stop you:

```python
import time

for plan in planned_orders:
    client.buy_limit(plan.symbol, plan.qty, plan.price)
    time.sleep(3)  # about 20 per minute at most
```

If your strategy needs more than 20 orders a minute, it is probably placing and cancelling too often. See the [fair trading guide](fair-trading.md): a high cancel rate can also look like market manipulation.

## 6. Handle a block calmly

If you go over a limit, calls raise `RateLimited` (HTTP 429) and the account is blocked for 60 seconds. Wait, then continue. Never retry in a tight loop: every retry during the block is refused and keeps it going.

```python
import time
from younit import RateLimited

try:
    client.buy_limit("COMI", 1, 70.0)
except RateLimited:
    time.sleep(60)
    # then decide whether the order is still worth placing
```

After waiting, check whether the order you wanted is still sensible. Prices may have moved.

## 7. Watch your orders with streaming

`buy()`, `sell()` and the other order calls return as soon as Younit accepts the request, with the order ID. By default (`confirm=True`) they also look the order up once and fill in its status at that moment, for example "Accepted". That is a snapshot: whether the order then fills, partly fills or is rejected happens afterwards, and the returned order does not change. Do not build your logic on it.

If you watch orders with the stream, you can pass `confirm=False` to skip that extra lookup (one read request per order).

Subscribe to the order stream instead, **before** you place the order, so you see every update from the first one:

```python
def on_order(update):
    print(
        f"Order {update.order_number}: {update.status_ui} "
        f"({update.executed_quantity}/{update.quantity} filled)"
    )


with Client() as client:
    client.streaming.subscribe_orders(on_update=on_order)  # subscribe first
    order = client.buy_limit("COMI", 1, 70.0)
    print("Sent, order ID", order.order_id)
    input("Watching orders. Press Enter to stop.\n")
```

The stream sends an update every time one of your orders is placed, filled, amended or cancelled. It is faster than asking for the order again, and it does not count toward your rate limits. Keep the callback short: it runs on a background thread.

## 8. Check before you retry an order

If an order call fails with a network error or a timeout, the order may still have reached the exchange. Before you send it again, check the order stream or your orders (`client.list_orders()`) so you do not buy twice.

## 9. Test small, then grow

- Start with quantity 1 and limit prices far from the market, then cancel.
- Watch your first runs live, during market hours, before leaving anything unattended.
- Keep a stop switch: a simple way to end the program and cancel its open orders.

## 10. Look after your API key

- Keep it in a `.env` file or an environment variable, never in your code. Add `.env` to `.gitignore`.
- Never paste it in a chat, a forum or a screenshot.
- Keys expire 7 days after you create them. When you see "The API key is invalid, expired or revoked", create a new key on the Younit API Key page.
- If a key leaks, revoke it immediately.

## 11. One account, one set of limits

Everything you run on the same account shares the same limits: two scripts, a notebook, and the MCP server in an AI assistant all count together. If you run several programs, give the important one (usually the trading one) most of the room.

## Questions

Contact [support@younit.io](mailto:support@younit.io).
