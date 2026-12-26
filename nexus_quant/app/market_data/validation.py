from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Iterable

from app.market_data.models import Candle, Market

TIMEFRAME_MS = {"5m": 300_000, "15m": 900_000, "30m": 1_800_000,
                "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000}


class DataValidationError(ValueError):
    pass


def _positive_finite(value: float, field: str, *, allow_zero: bool = False) -> None:
    if not isfinite(value) or (value < 0 if allow_zero else value <= 0):
        raise DataValidationError(f"{field} must be {'non-negative' if allow_zero else 'positive'} and finite")


def validate_market(market: Market) -> Market:
    if not market.exchange or not market.symbol or not market.exchange_symbol:
        raise DataValidationError("market identity is incomplete")
    if market.quote != "USDT":
        raise DataValidationError("only USDT-quoted linear perpetuals are accepted")
    if not market.symbol.endswith("USDT"):
        raise DataValidationError("canonical symbol is not USDT-quoted")
    _positive_finite(market.last_price, "last_price")
    _positive_finite(market.quote_volume_24h, "quote_volume_24h", allow_zero=True)
    if market.bid is not None:
        _positive_finite(market.bid, "bid")
    if market.ask is not None:
        _positive_finite(market.ask, "ask")
    if market.bid is not None and market.ask is not None and market.bid > market.ask:
        raise DataValidationError("crossed quote: bid exceeds ask")
    if market.observed_at_ms is not None and market.observed_at_ms <= 0:
        raise DataValidationError("ticker observation timestamp is invalid")
    return market


def validate_candles(
    candles: Iterable[Candle], timeframe: str, now_ms: int, *,
    min_bars: int = 55, max_missing_bars: int = 1,
) -> list[Candle]:
    if timeframe not in TIMEFRAME_MS:
        raise DataValidationError(f"unsupported timeframe: {timeframe}")
    interval = TIMEFRAME_MS[timeframe]
    rows = list(candles)
    if len(rows) < min_bars:
        raise DataValidationError(f"{timeframe}: requires at least {min_bars} candles, received {len(rows)}")
    previous = None
    for index, candle in enumerate(rows):
        for field in ("open", "high", "low", "close"):
            _positive_finite(float(getattr(candle, field)), field)
        _positive_finite(float(candle.volume), "volume", allow_zero=True)
        if candle.quote_volume is not None:
            _positive_finite(float(candle.quote_volume), "quote_volume", allow_zero=True)
        if candle.high < max(candle.open, candle.close, candle.low):
            raise DataValidationError(f"{timeframe}: invalid high/low envelope at index {index}")
        if candle.low > min(candle.open, candle.close, candle.high):
            raise DataValidationError(f"{timeframe}: invalid low/high envelope at index {index}")
        if candle.open_time_ms % interval != 0:
            raise DataValidationError(f"{timeframe}: candle timestamp is not interval-aligned")
        if candle.close_time_ms != candle.open_time_ms + interval - 1:
            raise DataValidationError(f"{timeframe}: invalid candle close timestamp")
        if candle.close_time_ms >= now_ms or not candle.confirmed:
            raise DataValidationError(f"{timeframe}: unconfirmed or still-forming candle included")
        if previous is not None:
            delta = candle.open_time_ms - previous
            if delta <= 0:
                raise DataValidationError(f"{timeframe}: duplicate or out-of-order candle timestamp")
            if delta % interval != 0:
                raise DataValidationError(f"{timeframe}: irregular candle spacing")
            missing = delta // interval - 1
            if missing > max_missing_bars:
                raise DataValidationError(f"{timeframe}: data gap of {missing} candle(s)")
        previous = candle.open_time_ms
    expected_last_open = (now_ms // interval) * interval - interval
    lag_ms = expected_last_open - rows[-1].open_time_ms
    if lag_ms > interval * max_missing_bars:
        raise DataValidationError(f"{timeframe}: latest confirmed candle is stale by {lag_ms // interval} interval(s)")
    if lag_ms < 0:
        raise DataValidationError(f"{timeframe}: future candle timestamp")
    return rows
