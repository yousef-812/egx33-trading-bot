# Changelog

All notable changes to `younit` will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added
- Paper trading (`EFG_PAPER_TRADING=true` or `Client(paper_trading=True)`): real market data, with orders and account data simulated locally in a paper account; no real order is ever sent. The same `Client` methods return the same models as live. Starting cash: `EFG_PAPER_CASH` (default 500,000 EGP). Stock fees: 2 EGP flat under 2,000 EGP, otherwise 15 bps (10 bps commission + 5 bps stamp duty). Market orders fill at the last price; reachable limit orders fill at once, others rest until a later call sees the price cross; DAY orders expire at the close; GTD orders at the close on their date. Fund orders reserve cash and fill according to the fund's rules (see `younit.fund_rules`): Money Market at once before the cut-off at the previous day's price, other funds on the next order day at the end-of-day price; USD funds are refused. `client.streaming.subscribe_orders` callbacks receive paper `OrderUpdate`s. State lives in `paper/<trading_id>/` under the SDK state folder. `client.paper_reset(cash=...)` backs up and starts a fresh account. See `guides/en/paper-trading.md`.
- `EFG_SIMULATION` and `EFG_PAPER_TRADING` cannot both be true (also not via `Client(paper_trading=True)` with simulation on): the SDK refuses to start, and the MCP server reports the error on every tool call. The paper trading guide explains the difference between the two modes.
- In paper mode the HTTP layer refuses every request to the six order endpoints before it is signed or sent (`PaperTradingGuardError`), and the trading signature and enrollment are never used.
- MCP server: in paper mode the instructions say so, every order tool result includes `"paper": true`, and a `paper_reset(cash, confirm)` tool is registered when write tools are enabled (it does nothing without `confirm=True`). The value cap and daily limit still apply. New guide topic `paper-trading` for `younit_guide` and the guide resources.
- `Client(profile_id=...)`: optional override for the trading profile ID used by orders, cancels, amends, order history and `list_orders`. When given, no lookup call is made. Not read from the environment.
- Guides shipped with the SDK in `younit/guides/en/`: getting started, SDK overview, trading setup (enrolling your computer), good practices, rate limits, market data, orders, funds, errors and fixes, using Younit with AI (MCP setup), paper trading, and the Younit Fair Trading Guide. `guides/en/README.md` lists them.
- `guides/en/sdk-overview.md`: the SDK on one page, written from the code: install and `Client`, methods by group (market data, account and portfolio, stock orders, fund orders, streaming, paper trading, device), the main fields of `Quote`, `Order`, `Position`, `Fund` and `OrderUpdate`, the errors to catch, and links to the examples and guides.
- A test checks that every `client.<name>(`, `client.streaming.<name>(` and model attribute named in the guides exists in the code.
- `younit.fund_rules`: one source of truth for EFG Hermes fund rules (Mutual Funds Training Material, Feb 2026), read from each fund's own fund-list row. Valuation: "Money Market" is backward (previous day's price), every other fund type forward (end-of-day price). Order days from `subscriptionsDays`/`redemptionsDays`, cut-off from `cutOffTime` (Cairo time), currency from `currencyShortName`. Missing fields fall back to forward, Sunday to Thursday, 12:00 and EGP (logged once). `rules_for(fund)` and `effective_order_day(fund, now, side="subscription")`. Public holidays are not handled. Used by paper trading and the MCP fund value cap.
- `Fund.subscription_days` and `Fund.redemption_days` (raw `subscriptionsDays`/`redemptionsDays` from the fund list).
- README: a short "Before you trade" section (platforms, enrollment, API key expiry, one `Client` per program, links to the guides).
- MCP server: the guides are served as resources (`younit://guides/<name>`, one per guide) and through a read-only `younit_guide(topic)` tool. Topics: `setup`, `getting-started`, `sdk-overview`, `good-practices`, `rate-limits`, `market-data`, `orders`, `funds`, `errors-and-fixes`, `mcp-setup`, `paper-trading`, `fair-trading`.
- MCP server: instructions for the AI at start (real money, rate limits, no retry loops, check `list_orders` before resending an order).
- MCP server: read-only `list_orders` tool for the client's open and recent orders. Every order tool tells the AI not to retry after a timeout or failure and to call `list_orders` first.
- MCP server: stock order tools (`buy`, `sell`, `amend_order`, `cancel_order`) add the order's live status (`status_ui`, executed and total quantity) from one shared order-stream subscription. If no status arrives within 8 seconds, or streaming is unavailable, they return `live_status: "unknown"` with a hint to check with `streaming_orders(order_id)` or `list_orders` instead of resending. The order request itself is unchanged. The subscription is closed after 5 minutes without a stock order call and when the server stops.
- MCP server: fund order tools (`buy_fund`, `sell_fund`, `cancel_fund_order`) return a hint that fund orders are processed at the daily price and should be checked later, not placed again.
- MCP server: `streaming_orders` takes an optional `order_id` filter.
- `examples/19_streaming_trades.py`: trade tape streaming and 1-minute candles.
- Arabic versions of the main guides in `younit/guides/ar/`: getting started, errors and fixes, and rate limits (the English guides stay the reference).
- Claude Desktop extension: "Paper trading" and "Paper starting cash (EGP)" settings.
- Paper engine: `uv run younit-paper` fills paper orders in the background. It follows live prices for every stock with an open paper order and fills a resting limit order at its limit price when the price crosses it (market open only); every 30 seconds it expires DAY/GTD orders after the close and executes due fund orders. It refuses to start unless paper trading is on, and only one engine runs per account (`paper/<trading_id>/.engine.lock`).
- Background fills in Claude Desktop: in paper mode the MCP server runs the paper engine in a background thread, unless one is already running for the account, and stops it on shutdown.
- The EFG-signed Windows signer (`younit/_bin/windows-amd64/younit-signer.exe`) is now committed; `.gitignore` keeps the rest of `_bin/` ignored.
- `Client.live_price(symbol, timeout=3.0)` returns the current price (`LivePrice`: `last`, `bid`, `ask`, today's `min_price`/`max_price`, `previous_close`, `source`) from a one-off streaming quote subscription. If the feed does not answer in time it falls back to `quote()` with `source="rest"` and logs a warning. `quote().last` can be the previous close during market hours. `LivePrice` is exported from `younit`.
- `SymbolUpdate.previous_close` (`m_ReferencePrice`, or `m_adjustedYestClose`), `min_price` and `max_price` (today's allowed range). `subscribe_quote` fills an empty `symbol`, `stock_id` and `name` from the subscription.
- `Client.today_candles(symbol, minutes=1)`: today's intraday OHLCV candles (Cairo time) built from the trade tape, which replays the day's trades on subscribe; trades are de-duplicated, DELETE rows dropped and the UTC times converted. `Client.today_open(symbol)`: today's real opening price (the first trade). New MCP tool `today_candles(symbol, minutes=15)` with the candles, real open, volume and trade count.
- Example 19 uses `today_candles` and `today_open`.
- Example 01 shows all three price sources: the `quote()` snapshot (price range and trading flags), `live_price()` and today's real open and hourly candles from `today_candles()`.
- `guides/en/install.md`: a step-by-step install guide for people who have never used Git or Python, on Windows (PowerShell, winget) and Mac and Linux (Terminal), written so an AI assistant can follow it or walk the user through it: find the operating system first, check Git and uv, ask for the folder, clone or pull, `uv sync`, create `.env` without overwriting it, add the keys in a text editor (never in the chat), test with `examples/01_quote.py`, common errors and next steps (paper trading). Served as MCP guide topic `install` (`younit_guide("install")` and `younit://guides/install`); the MCP server instructions tell the AI to follow it when the user asks to download, install or set up the SDK.
- Paper trading: when an order rests (a limit order that did not fill at once, or a pending fund order), the SDK logs one warning per `Client` that it only fills while a paper engine runs (`uv run younit-paper` or `uv run python -m younit.paper` in another terminal, or Claude Desktop with the Younit extension), and that only one engine should run per account.
- `python -m younit.paper` starts the paper engine, same as `younit-paper`, without the `younit-paper.exe` launcher (some antivirus tools quarantine it): `uv run python -m younit.paper`. The paper trading and install guides mention it.

### Changed
- Breaking: `SymbolUpdate.close` is renamed `session_close`. It is `m_ClosePrice`, today's closing price as calculated by the exchange so far, not the previous close; use `previous_close` for that. `SymbolUpdate.open` equals the previous close on this feed (documented). The MCP `streaming_quote` tool returns `previous_close`, `min_price` and `max_price` and no longer returns `close`.
- Paper trading prices orders with `live_price()` instead of `quote()`: market fills, the fill-at-once check of limit orders, the price band, resting-order checks and position values. The paper engine still fills from streamed updates.
- Examples 08 to 12 choose prices from `client.live_price()` and print its source.
- Guides moved from `younit/guides/` to `younit/guides/en/` (same file names). The MCP resource URIs (`younit://guides/<name>`) are unchanged.
- MCP server instructions now open with how to use the guides: Younit-specific questions (limits, order and fund rules, errors, setup, the SDK and the connector) are answered from the guides (`younit_guide`), which win over general knowledge; Younit limits, fees or rules are never invented; everything else is answered as usual, in the user's language. The safety rules (read-only mode, the order caps, rate limits, check `list_orders` before retrying) follow. The fair-trading reminder is now covered by the guides.
- Claude Desktop extension (`mcpb/manifest.json`): Windows only, because orders need the Windows signer for now.
- MCP tool descriptions match what the tools return: `quote` lists only the `Quote` fields and points to `streaming_quote` for the live price, change and volume; `streaming_quote` lists its fields (including change and volume); the order tools describe `order_id`, `status_text`, `live_status` and the `hint` to check `streaming_orders(order_id=...)` or `list_orders` instead of resending. Tests check that every field named in these descriptions is returned.
- Rate limits guide: limits are counted per network address for now (everything from the same internet connection shares them); counting per account is planned.
- Docs: trade tape documented in the `TradeUpdate` docstring and `tests/docs/models.md` (one event per trade; earlier trades of the day arrive first and out of order; `last_updated` is `HHMMSS` in UTC with no date); example numbering fixed in 16 to 18.
- The profile ID is now looked up once and cached for the session. `buy()`/`sell()`/`place_order()` no longer call buying power on every order. In real mode it is read from buying power, with the embedded-trading balance endpoint as the fallback. In simulation mode it is read from the balance endpoint, with buying power as the fallback.
- The `profile_id_balance_failed` warning now includes the HTTP status and the server's message (first 200 characters).
- A rejected API key ("The API key is invalid, expired or revoked") now raises `InvalidCredentials` with a clear message: check the Trading ID (not your account or client number) and the API key, and create a new key if it expired (keys expire 7 days after creation). The token request is not sent again on that client, so the login rate limit is not used up.
- MCP server: a rate-limited call (HTTP 429) now returns one clear tool error ("Rate limited by Younit. Wait at least 60 seconds before the next call; do not retry immediately."). The server never retries it.
- MCP server: `account_info` masks the email address and mobile number (for example `a***@domain`, `+20******1234`); the full values are no longer sent to the AI.
- MCP server: the value cap for fund orders (`buy_fund`, `sell_fund`) now uses quantity x the fund's latest price from the fund list, never the price the AI sends, so a low price can no longer slip a large order under the cap. The fund list is read at most once per Cairo day. If the price cannot be fetched, the order is refused ("Could not get the fund's latest price, so the order value cannot be checked. Try again later.").
- MCP server: every order tool (including `amend_order`) now refuses a zero, negative or non-numeric quantity or price even when the value cap is disabled.
- MCP server: the fund value cap reads the fund's rules from its fund-list row. Forward funds (all but Money Market) are valued at the fund-list price x 1.05, because their real price is the end-of-day NAV of the order day; Money Market funds at the fund-list price. The cached fund list keeps each fund's whole row.
- MCP server: while `EFG_MCP_MAX_ORDER_VALUE_EGP` is set, fund orders for funds not priced in EGP (the USD Fixed Income fund) are refused, because the cap is in EGP. With the cap off they are allowed as before.
- Order methods accept `expire` in any letter case (`"DAY"`, `"Day"`, `"GTD"`); any other value still raises `InvalidOrder`.
- MCP server: `streaming_orders` waits at most 30 seconds, and always unsubscribes before returning (success, timeout or error).
- The signer is now picked per platform from `younit/_bin/<os>-<processor>/` (Windows x64, also used on Windows on ARM; Linux x64 and ARM64; macOS Apple silicon). Only the Windows signer ships in this release. Windows behavior is unchanged.
- On Linux and macOS, device activation runs without an administrator prompt, and the enrollment notice no longer mentions Windows there.
- When trading is not available on a computer (no signer for the platform, signer missing, or signer not executable), the error now names the OS, processor and SDK version and asks the user to contact support@younit.io with the message. Market data and account features still work.
- Guides: troubleshooting for blocked order tools in Claude Desktop (`mcp-setup.md` and a row in `errors-and-fixes.md`): if Claude says the order tools are not available, set them (buy, sell, amend_order, cancel_order, buy_fund, sell_fund, cancel_fund_order) from Blocked to Ask in Settings → Extensions → Younit, and turn read-only mode off.

### Fixed
- Company names were missing wherever prices come from the stream (`LivePrice.name`, `SymbolUpdate.name`, and paper positions saved from a live price fill, e.g. HRHO). The symbol cache now keeps each stock's company name from the stock list it already loads (the `name` field production sends, or `stockName`, else `shortName`; no extra call), and `SymbolCache.name_for(symbol, market_id)` returns it, or None if the cache is not loaded yet (with `lazy_symbols=True` it never loads the list just for a name). `live_price()` and `subscribe_quote` use it when the stream leaves the name empty; the paper broker stores it on new orders and backfills held positions saved without a name.
- Paper trading: two programs using the same paper account (for example Claude Desktop and a script) could overwrite each other's orders, cash and positions, and reuse order IDs. Every change now takes a lock file in the account folder (`paper/<trading_id>/.lock`) and reloads the account first. If another program holds it for more than 30 seconds, the call raises `PaperAccountBusy`. New dependency: `filelock`.
- The signer is now included in the sdist and the wheel (it was skipped because `_bin/` is git-ignored).
- Correction to the 0.1.1 note on `EFG_SIMULATION`: the SDK `Client(simulation=True)` works. Only the MCP AI client bridge (`examples/mcp/ai_client`) blocks simulation mode.
- After an order is accepted, `buy()`/`sell()`/`place_order()` no longer raise if reading its status fails (any SDK error, timeout or network error in the `list_orders` confirmation). They return the order with `status_text = "Placed; status unknown, check list_orders"` and log a warning.
- Order inputs are checked before any request, in live and paper mode, and always raise `InvalidOrder`: quantity must be a whole number above 0 (not `True`, not `1.5`); a price, when given, must be a finite number above 0 (also without a price band, and for funds, where it is required); `expire` must be `"day"` or `"gtd"`; `amend_order`/`amend_fund_order` need a new quantity or price. Before, some of these reached the server or failed with a pydantic error.
- MCP server: `market_status` and `streaming_quote` wait between 1 and 30 seconds, whatever `timeout_seconds` asks for.
- Docstrings: `get_order` says the response has no status, can fail for closed orders, and points to `list_orders` and the order stream. `historical_prices` says `period` is the candle size (not a look-back window), `open` is usually the previous close, `close` is the last trade, and today's daily candle appears the next trading day. `quote` says it can show the previous close during market hours and points to streaming. The same notes are in the MCP tool descriptions.
- Docs: the `x-api-version` setting is `EFG_API_VERSION` (was documented as `younit_VERSION`); references to the removed `stream_top_movers` are gone; the README no longer links the missing `tests/live/README.md`; the MCP doc shows the GitHub install from the README instead of `pip install younit`.

---

## [0.1.1] - 2026-11-02

### Security
- MCP server: the per-order value cap (`EFG_MCP_MAX_ORDER_VALUE_EGP`) now applies to market orders. While the cap is on, orders without a limit price are rejected. `amend_order` now checks the new quantity x price. Reported privately by an external researcher.
- MCP server: orders with zero, negative or non-numeric quantity or price are rejected.
- MCP server: order tool descriptions no longer tell the AI that orders go to a paper-trading environment.
- `EFG_SIMULATION` is temporarily disabled while simulation mode is being verified; setting it to true now stops startup (SDK, MCP server and AI demos).

### Changed
- MCP server is read-only by default. Order tools are available only when `EFG_MCP_READONLY=false`.
- MCP safety settings can now be set in `.env` (environment variables take precedence). Invalid or negative limits fall back to the defaults; decimal values round down.
- The daily order limit resets at midnight Cairo time and is enforced atomically.
- AI client demos: the server receives only the settings it needs (LLM provider keys are no longer passed to it). Read-only vs trading is set by `READ_ONLY` in `_mcp_bridge.py`.
- Claude Desktop extension: new "Max orders per day" setting; "Max order value" defaults to 1000. After changing the extension's settings, quit Claude Desktop from the system tray and reopen it.

### Added
- `get_safety_settings` MCP tool, showing the effective safety settings.

### Fixed
- `quote()` no longer fails when the API omits `allowIntraDay` or `allowTPlus1`.

---

## [0.1.0] - 2026-10-30

Initial public release.

### Changed - Breaking
- Authentication now uses TRADING_ID and API_KEY via the public-keys token endpoint; EFG_PARTNER_ID, EFG_PARTNER_SECRET and EFG_TRADING_UUID are removed.
- Removed obsolete identity-host and OAuth-scope configuration. REST hosts
  are unchanged; Lightstreamer uses the trading ID and the refreshed token.
- The token response parser uses the production `accessToken`, `expiresIn`,
  and `tokenType` fields, accepting them inside `data` or at the top level.

### Added
- Initial implementation of the EFG ONE Python SDK
- `Client` class with full trading API coverage
- Automatic token lifecycle management with proactive and 401-triggered refresh
- MCP server with configurable safety controls
- Structured logging with mandatory credential redaction
- GitHub Actions CI/CD workflows
- `top_movers` MCP tool wrapping `Client.get_top_movers()` - returns the full
  tradeable-stock universe sorted by `change_pct` (gainers first, losers
  last), computed live over the streaming feed the same way the official
  EFG app does it.
- 9 new MCP tools, closing a gap where several `Client` methods already
  demonstrated in `examples/` had no MCP tool equivalent: `market_status`,
  `positions_split`, `fund_positions`, `list_by_class`,
  `list_same_day_eligible`, `list_otc` (read tools), and `buy_fund`,
  `sell_fund`, `cancel_fund_order` (write tools, same safety controls as
  `buy`/`sell`). MCP server now registers 30 tools total (23 read + 7 write).

### Fixed
- MCP server logs to stderr only; clear error when authentication fails at startup.
- MCP `sell` tool was missing the `settlement` parameter entirely, silently
  hardcoding the SDK's `"t2"` default - same-day (T0) sells (incl. limit
  orders, fixed earlier in `Client.sell()`/`place_order()`) were unreachable
  via MCP even though the underlying SDK already supported them. The tool
  now accepts `settlement="t0"|"t1"|"t2"` and passes it through to
  `Client.sell()`. `list_stocks`/`trending_stocks`/`search_stocks` MCP tool
  docstrings also updated to document `security_class_name` and
  `is_same_day_eligible` - these fields were already present in the
  returned data (full `StockInfo.model_dump()`) but undocumented, so an AI
  agent reading only the tool description wouldn't know to check them
  before attempting a same-day order.
- `top_gainers` / `top_losers` MCP tools. The backend team confirmed the
  underlying REST endpoint (`get_top_gainers_losers`) is not a dedicated
  server-side computation and may return incomplete/stale data - replaced
  by the `top_movers` MCP tool above so an AI agent can no longer pick the
  unreliable option. The SDK methods `Client.top_gainers()`/
  `Client.top_losers()` are unaffected and remain available for direct SDK use.
- Removed the single-leaf-cert TLS pinning workaround (`VERIFY_X509_PARTIAL_CHAIN`
  + `certs/efghermesone-identity.pem`) that was in place from ~2026-08 to
  2026-09-13 to route around what appeared to be a broken certificate chain
  on `tradingapis.efghermesone.com`. Live verification on 2026-09-13 confirmed
  the server now sends a complete, valid chain (leaf -> Thawte intermediate ->
  DigiCert root) and that a full real auth + API call flow succeeds
  end-to-end under standard system-trust TLS verification, so the pin (and
  its `SECLEVEL=1` cipher downgrade) was removed. The retired cert is kept
  at `diagnostics/efghermesone-identity-pinned-cert.pem` as a rollback
  safety net.

[Unreleased]: https://github.com/efg-hermes-younit/younit-python/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/efg-hermes-younit/younit-python/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/efg-hermes-younit/younit-python/releases/tag/v0.1.0