# Younit Fair Trading Guide

## Why this matters

Your algo trades in a real, regulated market, and the regulatory surveillance divisions watch all orders in real time. Certain trading patterns are illegal under Egyptian law, whether a person or a script places the orders. You must not engage in any form of Market Abuse, including but not limited to Insider Dealing, Market Manipulation, or Unlawful Disclosure of Inside Information (see the [Glossary](#glossary-and-reference) for definitions). This guide explains these behaviours in plain language so you can design your strategy to stay clear of them.

Three things to keep in mind:

- **The law looks at the effect and the intent behind your orders**, not just the trades that filled. Orders you placed and cancelled count too.
- **An algo repeats a pattern fast.** One bad rule in your code can produce hundreds of suspicious orders before you notice.
- **"My bot did it" is not a defence.** You are responsible for every order sent with your API key.

## Trading patterns to avoid

Each row below is a behaviour prohibited under Article 321 of the Executive Regulations of the Capital Market Law. The second column shows how it can slip into an algo without you meaning it.

| Don't | How it shows up in an algo | Why it gets flagged | Art. 321 item |
|---|---|---|---|
| Trade with yourself | Your buy and sell orders in the same stock match each other, so no real change of owner happens | Creates fake volume | 1 |
| Pre-arrange trades with others | You and a friend, classmate or contest teammate agree to buy what the other sells | Fakes activity in the stock | 2, 8 |
| Place orders you don't mean to fill (spoofing / layering) | Large orders placed to make demand or supply look bigger, then cancelled before they fill | Misleads others about real supply and demand | 7, 9, 12 |
| Place orders at unjustified prices | Buy or sell orders parked at the edge of the day's price limit, or far from the current price, with no real reason | Paints a misleading order book | 12 |
| Push the price up or down (ramping) | A loop that keeps placing each order slightly above (or below) the last trade to walk the price | Moves the price artificially | 10 |
| Set the opening or closing price (marking the close) | Heavy buying or selling in the opening session or the last minutes to fix the day's price | Distorts the reference price everyone uses | 10 |
| Pin the price at a level | Repeated orders that hold a stock at a target price, for example to protect a position | Price "stabilization" is also banned | 10 |
| Dominate a thin stock | Your orders become most of the bids or offers in a low-liquidity stock | Gives you control over its price | 13 |
| Withhold orders to move the price | Agreeing with others to stop buying or selling a stock to push its price | Manipulates supply and demand | 15 |

**A rule of thumb:** if an order only makes sense because of the effect it has on other traders, and not because you actually want to buy or sell at that price, don't send it.

## Sharing information and strategies

Manipulation is not only about orders. What you post or share can be manipulation too, especially in a community of traders.

- **Don't spread misleading or unverified news** about a stock or the market, in any channel: social media, group chats, forums, videos (Art. 321 items 3, 4, 6, 14).
- **Don't hint that a price is about to move** to get others to trade, especially in a stock you hold (item 4).
- **Don't trade ahead of people who follow you.** If others copy your strategy or signals, trading before them and selling into their orders is front-running. Telling others to trade ahead of known orders is banned too (item 11).
- **Don't run a pump-and-dump:** buying a stock, hyping it, then selling to the people who bought on your hype (items 3, 8, 14).
- **Don't offer trading advice or signals as a service** through an app or bot unless it is properly licensed. Sharing your code to learn together is fine; selling signals is a regulated activity.

## Inside information

Inside information is information about a company or its shares that is not yet public and could move the price once it is. Using it or passing it on is Market Abuse, whether you trade by hand or through an algo.

- **Don't trade on inside information.** For example, results, deals or board decisions you learn through your job, a relative or a friend at a listed company before they are announced (Insider Dealing).
- **Don't feed it into your algo.** A strategy that uses non-public information as an input is still insider dealing, even though the algo places the orders.
- **Don't pass it on to anyone,** including in group chats, forums or shared strategy code, unless it is part of the normal exercise of your profession or duties (Unlawful Disclosure of Inside Information).

## Your account, your key

- **Your API key is for your own account only.** Don't run your algo on a friend's or family member's account, and don't let anyone else use your key. Managing other people's money needs a licence.
- **Keep your key secret.** Never commit it to GitHub, paste it in a chat, or share it in a screenshot. If it leaks, revoke it immediately.
- **Treat your key like your trading password.** Every order sent with it is legally yours.

## If your algo gets flagged

When regulatory surveillance spots a suspicious pattern, the broker is contacted. Your API access may be paused while the orders are reviewed, and serious cases can be referred to the Financial Regulatory Authority (FRA). Being able to explain why each order made sense is your best protection.

## Checklist before you go live

- [ ] My algo never has a buy and a sell resting in the same stock at the same time
- [ ] Every order is one I actually want filled at that price
- [ ] My order prices stay close to the current market, not at the edges of the daily limit
- [ ] My order sizes are small relative to the stock's normal trading volume
- [ ] My cancel rate is reasonable; I'm not placing and cancelling in a tight loop
- [ ] I limit how many orders per second my code can send
- [ ] I have a stop switch in my code and I know how to revoke my key
- [ ] Each order has a unique client order ID, so retries don't create duplicates
- [ ] My code handles disconnects, stale prices, trading halts and trading-hour boundaries
- [ ] I trade only my own account and I'm not coordinating with anyone else's orders

## Glossary and reference

| Term | Meaning |
|---|---|
| Market Abuse | Behavior relating to financial markets which includes insider dealing, unlawful disclosure of inside information, and market manipulation |
| Insider Dealing | Using inside information to acquire or dispose of financial instruments to which that information relates, or attempting to do so, for one's own account or for the account of a third party |
| Unlawful Disclosure of Inside Information | Disclosing inside information to any other person, except where such disclosure is made in the normal exercise of a profession, or duties |
| Market Manipulation | Engaging in activities that give a false or misleading impression as to the supply of, or demand for, or price of, a financial instrument, or securing the price of one or several financial instruments at an abnormal or artificial level |
| Wash trade | Buying and selling to yourself so the trade looks real but ownership doesn't change |
| Spoofing / layering | Placing orders you plan to cancel, to make supply or demand look bigger than it is |
| Ramping | Walking a price up or down with a series of orders |
| Marking the close | Trading at the end of the session to fix the closing price |
| Front-running | Trading ahead of orders you know are coming, to profit from their price impact |
| Pump-and-dump | Hyping a stock you hold, then selling to the buyers you attracted |
| Daily price limit | The maximum move EGX allows a stock in one session |
| Price collar | A safety check that rejects orders priced too far from the current market |
| Kill switch | A way to instantly cancel open orders and stop an algo |

**Legal reference:** Capital Market Law No. 95 of 1992, Executive Regulations, Chapter 11 (Rules Prohibiting Price Manipulation and the Exploitation of Inside Information), Part 2, Article 321 (Prohibition of Price Manipulation). This guide is for education and is not legal advice.
