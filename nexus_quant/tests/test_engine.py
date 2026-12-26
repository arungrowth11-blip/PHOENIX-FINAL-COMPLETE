from app.engine.decision import evaluate_market
from app.engine.indicators import atr, atr_percent, ema, rsi
from tests.helpers import candles


def test_ema_requires_warmup():
    assert ema([1.0, 2.0, 3.0], 5) is None
    assert ema([1.0, 2.0, 3.0, 4.0, 5.0], 5) == 3.0


def test_wilder_rsi_is_bounded_and_monotonic_gain_is_100():
    value = rsi([float(i) for i in range(20)])
    assert value == 100.0


def test_atr_wilder_is_positive():
    rows = candles("30m", 60)
    assert atr(rows) is not None and atr(rows) > 0
    assert atr_percent(rows) is not None and atr_percent(rows) > 0


def test_missing_timeframe_fails_closed():
    result = evaluate_market("BTCUSDT", {"30m": candles("30m", 60)})
    assert result.decision == "WAIT"
    assert result.side is None


def test_extreme_momentum_is_not_treated_as_automatic_entry():
    data = {tf: candles(tf, 70, drift=0.001) for tf in ("4h", "1h", "30m")}
    result = evaluate_market("BTCUSDT", data, "TEST")
    assert result.decision == "WAIT"
    assert result.side is None
    assert result.rsi_30m is not None and result.rsi_30m > 68
