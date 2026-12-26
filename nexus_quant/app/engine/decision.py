from __future__ import annotations

from app.engine.indicators import atr, atr_percent, ema, rsi
from app.market_data.models import Candle
from app.models import MarketDecision

REQUIRED_TIMEFRAMES = ("4h", "1h", "30m")
MIN_BARS = 55
STOP_ATR_MULTIPLE = 1.5
TARGET_R_MULTIPLE = 2.0
MAX_ATR_PERCENT = 5.0


def _close(candle) -> float:
    return float(candle.close if hasattr(candle, "close") else candle[4])


def evaluate_market(symbol: str, candles_by_tf: dict[str, list[Candle]], exchange: str = "UNKNOWN") -> MarketDecision:
    """Transparent multi-timeframe trend screen. A candidate is not a trade recommendation."""
    closes_by_tf: dict[str, list[float]] = {}
    states: dict[str, int] = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        rows = candles_by_tf.get(timeframe)
        if rows is None or len(rows) < MIN_BARS:
            return MarketDecision(symbol, exchange, "WAIT", None, 0, None, None, None, None, None, None,
                                  f"Insufficient confirmed {timeframe} candles")
        closes = [_close(c) for c in rows]
        closes_by_tf[timeframe] = closes
        fast, slow = ema(closes, 20), ema(closes, 50)
        if fast is None or slow is None:
            return MarketDecision(symbol, exchange, "WAIT", None, 0, closes[-1], None, None, None, None, None,
                                  f"Indicator warm-up incomplete on {timeframe}")
        states[timeframe] = 1 if fast > slow else -1 if fast < slow else 0

    base = candles_by_tf["30m"]
    price = closes_by_tf["30m"][-1]
    rsi_value = rsi(closes_by_tf["30m"], 14)
    atr_value = atr(base, 14)
    atr_pct_value = atr_percent(base, 14)
    if rsi_value is None or atr_value is None or atr_pct_value is None:
        return MarketDecision(symbol, exchange, "WAIT", None, 0, price, rsi_value, atr_pct_value,
                              atr_value, None, None, "Required momentum/volatility data unavailable")

    alignment = sum(states.values())
    side = None
    if alignment == 3 and 50.0 <= rsi_value <= 68.0:
        side = "LONG"
    elif alignment == -3 and 32.0 <= rsi_value <= 50.0:
        side = "SHORT"

    if side and atr_pct_value <= MAX_ATR_PERCENT:
        stop_distance = STOP_ATR_MULTIPLE * atr_value
        stop = price - stop_distance if side == "LONG" else price + stop_distance
        target = price + TARGET_R_MULTIPLE * stop_distance if side == "LONG" else price - TARGET_R_MULTIPLE * stop_distance
        score = 60 + (10 if 52 <= rsi_value <= 62 or 38 <= rsi_value <= 48 else 0)
        score += 10 if atr_pct_value <= 3.5 else 0
        reason = (f"{side}: EMA20/EMA50 aligned on 4h/1h/30m; RSI14={rsi_value:.1f}; "
                  f"ATR14={atr_pct_value:.2f}%; stop/target are research references only")
        decision = "CANDIDATE_ONLY"
    else:
        stop = target = None
        score = 0
        decision = "WAIT"
        reason = (f"No qualified setup; trend 4h/1h/30m={states['4h']}/{states['1h']}/{states['30m']}; "
                  f"RSI14={rsi_value:.1f}; ATR14={atr_pct_value:.2f}%")
        if side and atr_pct_value > MAX_ATR_PERCENT:
            reason += "; volatility limit exceeded"
    return MarketDecision(symbol, exchange, decision, side, score, price, rsi_value,
                          atr_pct_value, atr_value, stop, target, reason)
