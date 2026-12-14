# Orders

Younit trades on the Egyptian Exchange (EGX and NILEX), in EGP, on Cairo time. This guide covers stock orders: placing, checking, amending and cancelling. Fund orders work differently; see [funds](funds.md).

Before your first order, read [trading setup](trading-setup.md): the first order enrolls your computer, with one Windows administrator prompt.

## Market hours

Orders trade **Sunday to Thursday, 10:00 to 14:30 Cairo time**. Market orders are only accepted while the market is open.

## Placing an order

```python
order = client.buy_limit("COMI", qty=10, price=80.5)  # limit buy
order = client.sell_limit("COMI", qty=10, price=95.0)  # limit sell
order = client.buy_market("COMI", qty=10)  # market buy
order = client.sell_market("COMI", qty=10)  # market sell
```

- **Quantity** is a whole number of shares above 0.
- **Limit price** must be above 0 and within **today's price limits** for that stock (the minimum and maximum in the quote). The SDK checks this before sending.
- **Market orders** fill at the best available prices. Use them carefully on stocks that trade little.
- **Expiry:** `expire="day"` (the default) ends at the close. `expire="gtd"` with an `expire_date` keeps the order until that date.

Bad input raises `InvalidOrder` **before anything is sent**. A refusal from the exchange raises `OrderRejected` with the server's reason.

Examples: `examples/08_buy_order_market.py`, `09_buy_order_limit.py`, `12_sell_order.py`.

## Before you place an order

- **Check your buying power:** `client.buying_power("COMI")`. Not enough cash gives the error "Suspended For Finance".
- **Check what you hold:** `client.positions()`. You can only sell shares you hold and that are available for sale.

## Order status

When you place an order, the SDK reads its status once and puts it on the returned order (`status_text`). **That is a snapshot** from right after the order was sent.

- **To see your open orders now:** `client.list_orders()`.
- **To follow an order until it fills:** use the order stream. It pushes every change (placed, partly filled, filled, cancelled) as it happens:

```python
def on_order(update):
    print(update)


sub = client.streaming.subscribe_orders(on_update=on_order)
```

Example: `examples/18_streaming_orders.py`. If you stream order updates, you can pass `confirm=False` when placing orders to skip the one-off status read.

- **`get_order(order_id)`** returns the order's details but **not its status**, and can fail on closed orders. Use `list_orders()` or the stream for status.
- **Past orders:** `client.order_history()`.

## If something goes wrong after sending

If the order is sent and accepted but reading the status fails, the SDK still returns the order with `status_text = "Placed; status unknown, check list_orders"`. **Do not send the order again.** Check `client.list_orders()` first. The same applies to timeouts: always check before retrying an order.

## Amending and cancelling

```python
client.amend_order(order.order_id, price=81.0)  # new price
client.amend_order(order.order_id, qty=5)  # new quantity
client.cancel_order(order.order_id)
```

An amend must change the quantity, the price or both. You can only amend or cancel orders that are still open.

Examples: `examples/10_amend_order.py`, `11_cancel_order.py`.

## Outside trading hours

If you place a DAY order when the exchange is not taking orders, the exchange gives the next working day, and the SDK places the order as a GTD order for that day. The returned order shows the new expiry. Cancel it if you did not want it to wait for the next session.

## Limits

Placing, amending and cancelling all count as orders: **20 per minute and at most 4 per second**. Go over and orders are blocked for 60 seconds. You can always cancel from the EFG ONE app while you wait. See [rate limits](rate-limits.md).

## Practise first

[Paper trading](paper-trading.md) runs the same code with real prices and simulated orders. It is the safe way to test a strategy before it touches real money. Also read the [fair trading guide](fair-trading.md) before running an algo live.

## Questions

[support@younit.io](mailto:support@younit.io)
