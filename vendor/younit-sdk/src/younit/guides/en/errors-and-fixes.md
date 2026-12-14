# Errors and fixes

Younit trades on the Egyptian Exchange (EGX and NILEX), in EGP, on Cairo time. This page lists the errors people meet most often, what they mean and what to do. Enrollment and device messages are in [trading setup](trading-setup.md).

When you contact [support@younit.io](mailto:support@younit.io), copy the **full message** (and any support ID). Never send your API key.

## Login and API key

| You see | What it means | What to do |
|---|---|---|
| "The API key is invalid, expired or revoked" (`InvalidCredentials`) | The Trading ID or the API key is wrong, or the key expired | Check that you used the **Trading ID** from the API Key page, not your account or client number. Keys expire after 7 days: create a new one. |
| Login works once, then many logins and HTTP 429 | A new `Client` is being created again and again | Create one `Client` and keep it open (see [good practices](good-practices.md)). Login is limited to 10 per minute. |

## Rate limits

| You see | What it means | What to do |
|---|---|---|
| HTTP 429, `RateLimited`, "Too many ... requests from your network" | You went over a limit | Wait 60 seconds. The block always lasts 60 seconds. Then slow down: see [rate limits](rate-limits.md). |
| HTTP 429 although your own script is slow | Another program on the same network uses the same limit (the limits are counted per network address) | Stop other scripts or the AI connector while you test, or use a different connection. |

## Blocked requests

| You see | What it means | What to do |
|---|---|---|
| An HTML page "Request Rejected ... Your support ID is: ..." (often with HTTP 200) | The security firewall refused the request, usually an unknown path or an unusual request | Send the **support ID** to support. If you call the API yourself, check the path and method. |
| `{"error":"bad_path"}` or `{"error":"not_found"}` | The path is not one of the Younit endpoints, or is malformed | Use the SDK methods, or check the path. |

## Orders

| You see | What it means | What to do |
|---|---|---|
| "the request signature could not be verified" (HTTP 401) | The order was not signed by an enrolled computer: this computer is not enrolled for this account, or an old version of the SDK or AI connector is running | Check `client.device_status()`. Update the SDK and the Claude Desktop extension to the latest version. If you changed computers, see [trading setup](trading-setup.md). |
| "Can Not Send Order By FIX .. Suspended For Finance" | Not enough cash or buying power for this order | Check `client.buying_power(symbol)` and lower the quantity. |
| "Current session doesn't support Market price order" | Market orders are only accepted while the market is open | Wait for the session (Sunday to Thursday, 10:00 to 14:30) or use a limit order. |
| "Orders are not being accepted at this time" | The exchange is not taking orders right now (closed or between sessions) | Check `client.market_status()` and try again when the market is open. |
| `InvalidOrder` before anything is sent | The SDK found a problem in your input: quantity not a whole number above 0, price not above 0, price outside today's limits, unknown `expire` value, or an amend with no new quantity or price | Fix the input. Nothing was sent. |
| `OrderRejected` | The exchange or the order service refused the order | Read the message: it is the server's reason. |
| Order returned with "Placed; status unknown, check list_orders" | The order **was sent and accepted**, but reading its status afterwards failed | Do **not** send it again. Check `client.list_orders()`. |
| Claude says the order tools are not available | The order tools are set to Blocked in Claude Desktop, or read-only mode is on | Open Claude Desktop → Settings → Extensions → Younit and set the order tools (buy, sell, amend_order, cancel_order, buy_fund, sell_fund, cancel_fund_order) from Blocked to Ask. Read-only mode in the Younit settings must also be off. See [using Younit with AI](mcp-setup.md). |
| An order you placed as DAY shows a later expiry date | Outside trading hours the exchange gives the next working day, and the SDK places the order as GTD for that day | Cancel it if you did not want it to wait for the next session. |

## Data

| You see | What it means | What to do |
|---|---|---|
| A quote during market hours shows yesterday's close | The REST quote can lag during the session | Use streaming for live prices (see [market data](market-data.md)). |
| No candle for today | Today's daily candle appears the next trading day | Use the trade tape for today (see [market data](market-data.md)). |
| `get_order` fails or has no status | That endpoint does not return a status and can fail on closed orders | Use `client.list_orders()` or the order stream. |

## Paper trading

| You see | What it means | What to do |
|---|---|---|
| "The market is closed. Paper orders trade Sunday to Thursday..." | Paper stock orders follow market hours | Try during market hours. |
| "EFG_SIMULATION and EFG_PAPER_TRADING cannot both be true" | Both test modes are on | Turn one off in `.env`. Use paper trading to practise. |
| "USD funds are not supported in paper trading yet" | Paper trading holds EGP only | Use an EGP fund. |

## Still stuck?

Email [support@younit.io](mailto:support@younit.io) with the full message, the SDK version (`uv pip show younit-sdk`) and what you were trying to do.
