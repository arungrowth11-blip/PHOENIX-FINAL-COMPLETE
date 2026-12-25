"""Deterministic OHLCV indicators; only confirmed candles are accepted."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

from core.outcomes import Outcome
from data.validator import validate_ohlcv


def _series(values: Sequence[float], name: str, minimum: int = 1) -> list[float]:
    data = [float(x) for x in values]
    if len(data) < minimum or not all(math.isfinite(x) for x in data):
        raise ValueError(f"{name} requires at least {minimum} finite observations")
    return data


def ema(values: Sequence[float], period: int) -> list[float]:
    data = _series(values, "EMA", period)
    if period < 1:
        raise ValueError("EMA period must be positive")
    alpha = 2.0 / (period + 1.0)
    result = [data[0]]
    for value in data[1:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return result


def rsi(values: Sequence[float], period: int = 14) -> list[float]:
    data = _series(values, "RSI", period + 1)
    if period < 2:
        raise ValueError("RSI period must be >= 2")
    changes = [data[i] - data[i - 1] for i in range(1, len(data))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = math.fsum(gains[:period]) / period
    avg_loss = math.fsum(losses[:period]) / period
    output = [50.0] * period

    def value(gain: float, loss: float) -> float:
        if gain == 0 and loss == 0:
            return 50.0
        if loss == 0:
            return 100.0
        rs = gain / loss
        return 100.0 - 100.0 / (1.0 + rs)

    output.append(value(avg_gain, avg_loss))
    for index in range(period, len(changes)):
        avg_gain = ((period - 1) * avg_gain + gains[index]) / period
        avg_loss = ((period - 1) * avg_loss + losses[index]) / period
        output.append(value(avg_gain, avg_loss))
    return output


def true_range(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
) -> list[float]:
    high = _series(highs, "highs")
    low = _series(lows, "lows")
    close = _series(closes, "closes")
    if not (len(high) == len(low) == len(close)):
        raise ValueError("OHLC series lengths must match")
    if len(close) < 2:
        raise ValueError("true range requires at least two candles")
    result = [high[0] - low[0]]
    for i in range(1, len(close)):
        result.append(max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1]),
        ))
    if any(x < 0 for x in result):
        raise ValueError("invalid OHLC range")
    return result


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float]:
    ranges = true_range(highs, lows, closes)
    if period < 1 or len(ranges) < period:
        raise ValueError("ATR history is insufficient")
    current = math.fsum(ranges[:period]) / period
    output = [current]
    for item in ranges[period:]:
        current = ((period - 1) * current + item) / period
        output.append(current)
    return output


def realized_volatility(
    closes: Sequence[float],
    period: int = 20,
    annualization: float = 1.0,
) -> float:
    data = _series(closes, "realized volatility", period + 1)
    if period < 2 or annualization <= 0 or not math.isfinite(annualization):
        raise ValueError("invalid realized volatility parameters")
    returns = [math.log(data[i] / data[i - 1]) for i in range(len(data) - period, len(data))]
    mean = math.fsum(returns) / len(returns)
    variance = math.fsum((x - mean) ** 2 for x in returns) / (len(returns) - 1)
    return math.sqrt(max(variance, 0.0) * annualization)


@dataclass(frozen=True, slots=True)
class FeatureSnapshot:
    close: float
    ema_fast: float
    ema_slow: float
    rsi: float
    atr: float
    realized_volatility: float
    return_1: float
    timestamp: str


def build_feature_snapshot(
    candles: Sequence[Mapping[str, object]],
    *,
    ema_fast_period: int = 8,
    ema_slow_period: int = 21,
    rsi_period: int = 14,
    atr_period: int = 14,
    volatility_period: int = 20,
) -> FeatureSnapshot:
    """Build a latest-bar feature vector with strict confirmation checks."""
    if not candles:
        raise ValueError("no candles supplied")
    if any(row.get("confirmed") is not True for row in candles):
        raise ValueError("unconfirmed candle supplied")
    if validate_ohlcv(list(candles)) is not Outcome.OK:
        raise ValueError("OHLCV validation failed")
    timestamps = [str(row.get("timestamp", row.get("open_time", ""))) for row in candles]
    if any(not x for x in timestamps):
        raise ValueError("candle timestamp missing")
    closes = [float(row["close"]) for row in candles]
    highs = [float(row["high"]) for row in candles]
    lows = [float(row["low"]) for row in candles]
    needed = max(ema_slow_period, rsi_period + 1, atr_period, volatility_period + 1)
    if len(candles) < needed:
        raise ValueError("insufficient warm-up candles")
    fast = ema(closes, ema_fast_period)
    slow = ema(closes, ema_slow_period)
    rsi_values = rsi(closes, rsi_period)
    atr_values = atr(highs, lows, closes, atr_period)
    vol = realized_volatility(closes, volatility_period)
    result = FeatureSnapshot(
        close=closes[-1],
        ema_fast=fast[-1],
        ema_slow=slow[-1],
        rsi=rsi_values[-1],
        atr=atr_values[-1],
        realized_volatility=vol,
        return_1=(closes[-1] / closes[-2]) - 1.0,
        timestamp=timestamps[-1],
    )
    numeric = (result.close, result.ema_fast, result.ema_slow, result.rsi,
               result.atr, result.realized_volatility, result.return_1)
    if not all(math.isfinite(x) for x in numeric):
        raise ValueError("feature calculation produced non-finite output")
    return result
