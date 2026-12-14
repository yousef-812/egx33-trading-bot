"""Today's trades and intraday candles from the trade tape (SecurityTrades stream).

On subscribe the server sends the day's trades so far, not in time order and
sometimes more than once, then live trades. Each trade time is ``"HHMMSS"`` in
UTC with no date. These helpers turn those events into sorted, de-duplicated
trades in Cairo time and build OHLCV candles from them. No network calls.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from younit.models.market_data import HistoricalCandle
from younit.models.streaming import TradeUpdate

CAIRO_TZ = ZoneInfo("Africa/Cairo")
SESSION_OPEN = time(10, 0)  # Cairo; candles are aligned to the open
SESSION_MINUTES = 270  # 10:00 to 14:30

TimedTrade = tuple[datetime, TradeUpdate]


def validate_minutes(minutes: object) -> int:
    """Candle size in minutes: divides 60, or a multiple of 60 up to the session length.

    Raises:
        ValueError: For any other value.
    """
    if (
        isinstance(minutes, bool)
        or not isinstance(minutes, int)
        or minutes <= 0
        or not (60 % minutes == 0 or (minutes % 60 == 0 and minutes <= SESSION_MINUTES))
    ):
        raise ValueError(
            "minutes must divide 60 (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60) or be a "
            f"multiple of 60 up to {SESSION_MINUTES} (the session length), got {minutes!r}"
        )
    return minutes


def trade_time(hhmmss: str | None, utc_date: date) -> datetime | None:
    """An ``"HHMMSS"`` UTC trade time on ``utc_date``, converted to Cairo time."""
    text = (hhmmss or "").strip()
    if not text.isdigit() or len(text) > 6:
        return None
    try:
        utc_time = datetime.strptime(text.zfill(6), "%H%M%S").time()
    except ValueError:
        return None
    return datetime.combine(utc_date, utc_time, tzinfo=UTC).astimezone(CAIRO_TZ)


def _ticket_key(ticket: str | None) -> tuple[int, str]:
    # Numeric tickets sort as numbers; anything else after them as text.
    if ticket and ticket.isdigit():
        return (0, ticket.zfill(20))
    return (1, ticket or "")


def timed_trades(events: Iterable[TradeUpdate], utc_date: date) -> list[TimedTrade]:
    """De-duplicated trades with their Cairo time, sorted by time then ticket number.

    ``events`` are in arrival order. The last event per key (or ticket number)
    wins; a key whose last event is DELETE is dropped, as are trades with no
    price or no time.
    """
    latest: dict[str, TradeUpdate] = {}
    for event in events:
        trade_id = event.key or event.ticket_number
        if trade_id is None:
            continue
        if (event.command or "").upper() == "DELETE":
            latest.pop(trade_id, None)
        else:
            latest[trade_id] = event
    timed: list[TimedTrade] = []
    for trade in latest.values():
        if trade.price is None or trade.price <= 0:
            continue
        when = trade_time(trade.last_updated, utc_date)
        if when is not None:
            timed.append((when, trade))
    timed.sort(key=lambda item: (item[0], _ticket_key(item[1].ticket_number)))
    return timed


def build_candles(trades: list[TimedTrade], minutes: int) -> list[HistoricalCandle]:
    """OHLCV candles of ``minutes`` size from sorted trades, oldest first.

    Open is the first trade, close the last, volume the sum. The timestamp is
    the candle start in Cairo time (buckets aligned to the 10:00 open).
    """
    validate_minutes(minutes)
    bucket = minutes * 60
    candles: dict[datetime, HistoricalCandle] = {}
    for when, trade in trades:
        session_open = datetime.combine(when.date(), SESSION_OPEN, tzinfo=CAIRO_TZ)
        offset = int((when - session_open).total_seconds())
        start = session_open + timedelta(seconds=(offset // bucket) * bucket)
        price = float(trade.price or 0.0)
        volume = float(trade.volume or 0)
        candle = candles.get(start)
        if candle is None:
            candles[start] = HistoricalCandle(
                timestamp=start, open=price, high=price, low=price, close=price, volume=volume
            )
        else:
            candle.high = max(candle.high, price)
            candle.low = min(candle.low, price)
            candle.close = price
            candle.volume += volume
    return [candles[start] for start in sorted(candles)]
