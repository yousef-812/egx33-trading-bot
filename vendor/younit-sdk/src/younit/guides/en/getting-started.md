# Getting started with Younit

Younit is EFG Hermes's trading API for the Egyptian Exchange (EGX, including NILEX). Prices are in EGP and all times are Cairo time. This guide takes you from nothing to your first price and your first order.

## What you need

- **An EFG Hermes ONE account** with Younit enabled.
- **A Trading ID and an API key** from the Younit API Key page on the EFG ONE website.
- **Python 3.11 or newer**, or [uv](https://github.com/astral-sh/uv), which installs Python for you.
- **To place orders:** a Windows 10 or 11 computer with a TPM 2.0 security chip. Market data works on any computer. See [trading setup](trading-setup.md).

## 1. Get your Trading ID and API key

On the EFG ONE website, open the **Younit API Key** page and create a key.

- **The Trading ID is not your account number or client number.** Copy it from the API Key page. Using the wrong number is the most common reason a first login fails.
- **API keys expire 7 days after you create them.** When yours expires, create a new one on the same page.
- **Treat the API key like a password.** Never share it, paste it in chats or commit it to Git.

## 2. Install the SDK

Install uv, then download the SDK and install it:

```bash
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

git clone https://github.com/efg-hermes-younit/younit-python.git
cd younit-python
uv sync
```

## 3. Add your credentials

Copy the template and fill in your two values:

```bash
cp .env.example .env
```

```dotenv
TRADING_ID=your-trading-id
API_KEY=your-api-key
```

The `.env` file is ignored by Git, so it stays on your computer.

## 4. Your first price

```python
from younit import Client

with Client() as client:
    quote = client.quote("COMI")
    print(quote)
    print("Market:", client.market_status())
```

Run it with `uv run python first_price.py`. If you see a price, your login works.

## 5. Your first order

Your first order also **enrolls your computer**: Windows shows one administrator prompt, and you choose **Yes**. After that, orders are signed automatically. Details in [trading setup](trading-setup.md).

Start small, with a limit order well below the market price so it does not fill, then cancel it:

```python
from younit import Client

with Client() as client:
    last = client.live_price("COMI").last
    order = client.buy_limit("COMI", qty=1, price=round(last * 0.95, 2))
    print(order)
    print("Cancelled:", client.cancel_order(order.order_id))
```

The market is open **Sunday to Thursday, 10:00 to 14:30 Cairo time**.

## Practise without real money

Turn on [paper trading](paper-trading.md) (`EFG_PAPER_TRADING=true` in `.env`). Your code runs unchanged with real market data, but orders, cash and positions are simulated on your computer and nothing is sent.

## Next steps

| Read | When |
|---|---|
| [Good practices](good-practices.md) | Before you write a loop or an algo |
| [Rate limits](rate-limits.md) | To know how often you can call the API |
| [Market data](market-data.md) | Quotes, streaming, candles and the trade tape |
| [Orders](orders.md) | Order types, status, amend and cancel |
| [Errors and fixes](errors-and-fixes.md) | When something goes wrong |
| [Using Younit with AI](mcp-setup.md) | To trade and research through Claude Desktop |
| [Fair trading](fair-trading.md) | Before you go live with an algo |

The `examples` folder has a short script for almost every task (`examples/01_quote.py` to `examples/19_streaming_trades.py`).

Questions: [support@younit.io](mailto:support@younit.io)
