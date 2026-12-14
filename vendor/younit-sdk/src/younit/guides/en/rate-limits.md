# Younit API rate limits

Every Younit account has limits on how often it can call the API. They protect the platform and keep it fast for everyone. This page lists the limits, what happens when you hit one, and how to stay well under them.

## The short version

- **Orders:** 20 per minute in total, and at most 4 per second.
- **Reads** (quotes, balances, positions, open orders, stock lists): 200 per minute in total, and at most 10 per second.
- **Heavy reads** (full stock list, order history, fund charts, price history): 20 per minute and 5 per second, for each one separately.
- **Login:** 10 per minute and 2 per second. **Enrollment:** 3 per hour.
- **Go over any limit, per minute or per second, and you are blocked for 60 seconds.** Blocked requests get HTTP 429.

A normal script that keeps one `Client` open (see [good practices](good-practices.md)) stays far below all of these.

## Limits per endpoint group

The SDK calls these endpoints for you. You only need this table if you want to know which calls share a limit.

### 1. Login and enrollment

| Endpoint | Limit |
|---|---|
| `POST /api/public-keys/token` (login) | 10 per minute, 2 per second, per account |
| `POST /api/public-keys/devices/enroll` | 3 per hour, per API key |

If you go over: the account cannot log in for 60 seconds (a token it already has keeps working), or the API key cannot enroll for 60 seconds.

The SDK logs in once when you create a `Client` and reuses the token for its whole life. Logging in often almost always means a `Client` is being created again and again.

### 2. Orders (signed by your computer's security chip)

| Endpoint |
|---|
| `POST /api/v1/orders/normal` (place stock order) |
| `PATCH /api/v1/orders/normal/{orderId}` (amend stock order) |
| `POST /api/v1/orders/normal/{orderId}/cancel` (cancel stock order) |
| `POST /api/v1/orders/fund` (place fund order) |
| `PATCH /api/v1/orders/fund/{orderId}` (amend fund order) |
| `POST /api/v1/orders/fund/{orderId}/cancel` (cancel fund order) |

**Limit:** 20 per minute for all six together, and at most 4 per second.

If you go over: the account is blocked for 60 seconds on all six, **cancels included**. You can always cancel an order from the EFG ONE app while you wait.

Amends and cancels count as orders. A strategy that keeps amending or cancelling uses the same 20 per minute.

### 3. Reads

| Endpoint |
|---|
| `GET /api/stocks/stock-trading-info/{marketId}/{stockId}` (quote) |
| `GET /api/v1/trading/buying-power/normal/{stockId}` |
| `GET /core-services/embedded-trading/balance/{stockId}` |
| `GET /api/account-utils/GetAccountInfo` |
| `GET /api/portfolio/GetPortfolioSummary` |
| `GET /api/portfolio/GetStocksPortfolio` |
| `GET /api/portfolio/GetPortfolioSecurities` |
| `GET /api/v1/orders/{orderId}/info` |
| `POST /core-services/Orders` (open orders, read only) |
| `GET /api/stocks/stock-lists-types/{marketId}` |
| `GET /api/stocks/stocks-by-list-type/{type}/{id}/{marketId}` |
| `GET /api/stocks/stocks-analytics/{marketId}/TrendingStocks` |
| `GET /api/stocks/top-gainers-losers/{marketId}` |
| `GET /api/Funds/{marketId}` |

**Limit:** 200 per minute and at most 10 per second, for all 14 together.

If you go over: the account is blocked for 60 seconds on these 14 endpoints.

For live prices, use streaming instead of asking for a quote in a loop. Streaming does not count toward these limits.

### 4. Heavy reads

| Endpoint |
|---|
| `GET /api/stocks/market/{marketId}` (full stock list, about 0.5 MB) |
| `GET /api/stocks/order-history/{marketId}/{profileId}` |
| `GET /api/Funds/order-history/{marketId}/{profileId}` |
| `GET /api/Funds/PerformanceChart/{marketId}/{fundId}/{type}` |
| `GET /api/charts/GetChartingHistoricalDataFeed` (price history) |

**Limit:** 20 per minute and 5 per second, for each endpoint separately.

If you go over: the account is blocked for 60 seconds on that endpoint.

The SDK downloads the full stock list once when a `Client` starts and keeps it. Price history and order history change slowly: fetch them once and keep the result instead of asking again in every loop.

## When you get blocked (HTTP 429)

1. **Stop sending** to that group. Every request during the block is refused and does not shorten it.
2. **Wait 60 seconds.** The block always lasts 60 seconds.
3. **Then fix the cause.** A block almost always means a loop that runs too often, or a `Client` created inside a loop.

Do not retry immediately in a loop. Instant retries keep the block going.

## Things that are easy to miss

- **Limits are counted per network address for now.** Everything sent from the same internet connection shares the limits: two scripts, a script and the AI connector, or different people on the same office or home network. If you are blocked without having sent much, this is the likely reason. Counting per account is planned.
- **Refused requests count.** A request the server rejects (wrong price, unknown order) still counts toward the limit.
- **Per second matters too.** Twenty orders sent in one burst break the 4 per second limit even though they are within 20 per minute. Spread them out.

## Questions

Contact [support@younit.io](mailto:support@younit.io). If you were blocked, include the time and the error message you received.
