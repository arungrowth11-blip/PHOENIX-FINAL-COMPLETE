from __future__ import annotations

from math import isfinite
from typing import Sequence


def ema(values: Sequence[float], period: int) -> float | None:
    if period < 2 or len(values) < period or any(not isfinite(float(x)) for x in values):
        return None
    alpha = 2.0 / (period + 1.0)
    current = sum(float(x) for x in values[:period]) / period
    for item in values[period:]:
        current = alpha * float(item) + (1.0 - alpha) * current
    return current if isfinite(current) else None


def rsi(values: Sequence[float], period: int = 14) -> float | None:
    """Wilder RSI, with the classic initial simple average and recursive smoothing."""
    if period < 2 or len(values) < period + 1 or any(not isfinite(float(x)) for x in values):
        return None
    changes = [float(values[i]) - float(values[i - 1]) for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((period - 1) * avg_gain + gain) / period
        avg_loss = ((period - 1) * avg_loss + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    result = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return result if isfinite(result) else None


def atr(candles: Sequence, period: int = 14) -> float | None:
    """Wilder ATR over canonical Candle objects or Binance-style OHLCV rows."""
    if period < 2 or len(candles) < period + 1:
        return None
    def fields(c):
        if hasattr(c, "high"):
            return float(c.high), float(c.low), float(c.close)
        return float(c[2]), float(c[3]), float(c[4])
    true_ranges = []
    for index in range(1, len(candles)):
        high, low, _ = fields(candles[index])
        _, _, prev_close = fields(candles[index - 1])
        true_ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    current = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        current = ((period - 1) * current + tr) / period
    return current if isfinite(current) and current > 0 else None


def atr_percent(candles: Sequence, period: int = 14) -> float | None:
    close = float(candles[-1].close if hasattr(candles[-1], "close") else candles[-1][4]) if candles else 0.0
    value = atr(candles, period)
    if close <= 0 or value is None:
        return None
    return value / close * 100.0
