# Mutual funds

Younit lets you subscribe to (buy) and redeem (sell) EFG Hermes mutual funds. Funds are priced in their own currency (most in EGP) and all times are Cairo time. Fund orders do **not** work like stock orders: they are not matched on the exchange, they execute once a day at the fund's price.

## The funds

```python
funds = client.list_funds()
for f in funds:
    print(f.fund_id, f.name, f.nav, f.currency)
```

The fund list also carries each fund's rules: its cut-off time and the days it accepts subscriptions and redemptions. The SDK reads these rules from the list, so they always match what EFG Hermes publishes.

The EFG Hermes funds are a Money Market fund, an Equity fund, an Equity Shariah fund, a Gold fund and a USD Fixed Income fund.

## How a fund order executes

1. **Cut-off.** Each fund has a daily cut-off time (shown in the fund list). An order placed before the cut-off on one of the fund's order days counts for that day. After the cut-off, or on a day the fund does not take orders, it counts for the fund's next order day.
2. **Price.** It depends on the fund type:
   - **Money Market:** priced at the **previous day's price**, which is already known when you order.
   - **All other funds:** priced at the **end-of-day price** of the order's day, which is only known after that day ends. You place the order without knowing the exact price.
3. **Cash and units.** When you subscribe, your cash is **reserved**. At execution you get as many **whole units** as the reserved cash covers at the fund's price, up to the units you asked for, and the rest of the cash is released.
4. **Order days.** Most funds take orders Sunday to Thursday. Some differ: for example, the **USD Fixed Income fund redeems only once a week**. The fund list shows each fund's days.

Public holidays move these dates too.

## Placing fund orders

```python
order = client.buy_fund(fund_id=fund.fund_id, qty=2, price=fund.nav)
fund_position = client.fund_position(fund.fund_id)
order = client.sell_fund(fund_id=fund_position.fund_id, qty=2, price=fund_position.market_price)
client.cancel_fund_order(order.order_id)
```

- **Quantity** is a whole number of units above 0. **A price is required** and must be above 0; use the fund's latest price (`nav`) from the list.
- **Your fund holdings:** `client.fund_positions()`. You can only redeem units that are available for sale (`qty_valid_for_sale`).
- **Fund performance:** `client.fund_performance(fund_id, filter_type=3)`.

Examples: `examples/05_funds.py`, `13_buy_fund_order.py`, `14_cancel_fund_order.py`, `15_sell_fund_order.py`.

Fund orders count toward the same order limit as stock orders: 20 per minute in total. See [rate limits](rate-limits.md).

## In paper trading

[Paper trading](paper-trading.md) follows the same rules from the fund list: cut-off, order days, Money Market at the previous day's price, other funds at the next day's published price, cash reservation and whole units. **USD funds are not available in paper trading yet.**

## Through the AI connector

When you buy funds through Claude Desktop, the order value cap checks the fund's latest listed price, not the price the AI passes. For funds priced at the end of the day, it adds 5% because the real price is not known yet. **USD funds are refused while the cap is on**, because the cap is in EGP. See [using Younit with AI](mcp-setup.md).

## Questions

[support@younit.io](mailto:support@younit.io)
