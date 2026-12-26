from __future__ import annotations

from app.market_data.models import Candle, Market
from app.market_data.validation import TIMEFRAME_MS


def candles(timeframe: str = "30m", count: int = 80, *, base: float = 50000.0,
            drift: float = 0.0008, end_ms: int = 1798243200000) -> list[Candle]:
    interval = TIMEFRAME_MS[timeframe]
    last_open = end_ms - (end_ms % interval) - interval
    first = last_open - (count - 1) * interval
    rows = []
    price = base * (1 - drift * count)
    for i in range(count):
        open_time = first + i * interval
        close = price * (1 + drift)
        rows.append(Candle(open_time, open_time + interval - 1, price, max(price, close) * 1.002,
                           min(price, close) * 0.998, close, 100.0, 5_000_000.0, True))
        price = close
    return rows


def market(exchange: str = "BYBIT_LINEAR", symbol: str = "BTCUSDT",
           observed_at_ms: int = 1798243200000, last_price: float = 50000.0) -> Market:
    return Market(exchange, symbol, symbol, "BTC", "USDT", 1_000_000_000.0,
                  last_price, last_price - 1.0, last_price + 1.0, observed_at_ms)


def candidate_candles(timeframe: str, count: int = 60, *, end_ms: int = 1798252200000) -> list[Candle]:
    """Deterministic test-only trending series that passes the documented candidate filter."""
    interval = TIMEFRAME_MS[timeframe]
    last_open = (end_ms // interval) * interval - interval
    first = last_open - (count - 1) * interval
    price = 48_000.0
    deltas = (0.002, 0.002, -0.002, 0.002, -0.002)
    rows = []
    for i in range(count):
        open_price = price
        close = price * (1 + deltas[i % len(deltas)])
        rows.append(Candle(first + i * interval, first + (i + 1) * interval - 1,
                           open_price, max(open_price, close) * 1.002,
                           min(open_price, close) * 0.998, close, 100.0,
                           5_000_000.0, True))
        price = close
    return rows
