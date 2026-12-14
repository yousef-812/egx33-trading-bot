# Using Younit with AI (Claude Desktop)

Younit comes with an AI connector (an MCP server), so you can ask Claude about EGX prices, your portfolio and these guides in plain language, and, if you allow it, place orders. Younit covers the Egyptian Exchange (EGX and NILEX), in EGP, on Cairo time.

## Install the Claude Desktop extension

1. Download `younit.mcpb` from the latest Younit release.
2. Open Claude Desktop, go to **Settings, Extensions**, and install the file (or double-click it).
3. Fill in your settings (below) and restart Claude Desktop.

**Updating:** uninstall the old Younit extension first, then install the new file. An old version can keep running otherwise, and old versions cannot sign orders.

**Troubleshooting:** If Claude says the order tools are not available, open Claude Desktop → Settings → Extensions → Younit and set the order tools (buy, sell, amend_order, cancel_order, buy_fund, sell_fund, cancel_fund_order) from Blocked to Ask. Read-only mode in the Younit settings must also be off.

## Settings

| Setting | Default | What it does |
|---|---|---|
| Trading ID | (required) | From the Younit API Key page. Not your account number. |
| API Key | (required) | From the same page. Stored securely by Claude Desktop. Keys expire after 7 days. |
| Read-only mode | **On** | While on, Claude can only read: prices, portfolio, orders, guides. No orders can be placed. |
| Max order value (EGP) | 1,000 | The largest order (quantity x limit price) Claude may send. While this cap is on, **market orders are refused**, so Claude must use a limit price. 0 turns the cap off. |
| Max orders per day | 100 | The most orders Claude may send in a day. Resets at midnight Cairo time and when Claude Desktop restarts. 0 turns the limit off. |
| Paper trading | Off | Real market data, simulated orders and account, nothing sent. See [paper trading](paper-trading.md). |
| Paper starting cash (EGP) | 500,000 | Starting cash of a new paper account. |

Start with read-only on. When you turn it off, keep the order cap low until you trust your setup.

## Placing orders through Claude

- The **first order enrolls your computer**, with one Windows administrator prompt, exactly as with the SDK. See [trading setup](trading-setup.md). One computer trades for one account.
- After each order, Claude can check its live status from the order stream, and list your open orders.
- If an order times out or fails, Claude is told to **check your open orders before trying again**, so the same order is not sent twice.
- Orders through Claude count toward the same limits as your own scripts: 20 per minute. Running scripts and Claude at the same time on the same network shares the limits. See [rate limits](rate-limits.md).

## What you can ask

- "What's the price of COMI?" or "How did HRHO do this month?"
- "Show my portfolio and today's open orders."
- "Buy 10 COMI at 80.5" (when read-only is off).
- "What are the Younit rate limits?" or "Why did my order fail with Suspended For Finance?" Claude answers from these guides.
- "Help me write a script that alerts me when a stock moves 3%." Claude can use the SDK guide to write code with the real method names.

Claude uses the Younit guides as the source of truth for Younit's rules and limits, and answers other questions (strategy, coding, general markets) as it normally would. You can ask in Arabic or English.

## Privacy

Account details sent to Claude are masked (for example your email and mobile number). Never paste your API key into a chat.

## Running it another way

You can also run the connector from the SDK (`younit-mcp`) and configure Claude Desktop by hand: see `examples/mcp/claude_desktop_setup.md`.

## Questions

[support@younit.io](mailto:support@younit.io)
