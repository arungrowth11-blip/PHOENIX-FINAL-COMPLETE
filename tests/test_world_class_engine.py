"""Regression tests for the PHOENIX paper-only decision vertical slice."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from backtest import BacktestBar, BacktestEngine, BacktestIntent
from execution import PaperBroker, PaperOrder
from features import (
    MultiTimeframeContext, TimeframeEvidence, atr, build_feature_snapshot,
    ema, realized_volatility, rsi,
)
from regime import HMMEstimator, HMMState, Regime, RegimeEngine
from risk import cvar_check, drawdown_check, kelly_fraction, max_position_size, risk_gate
from strategies import SignalDirection, generate_trend_signal


def test_position_sizing_respects_risk_and_notional_caps() -> None:
    qty = max_position_size(10_000, 100, 95, risk_pct=0.5, max_position_pct=5)
    assert qty > 0
    assert qty * 100 <= 500.0 + 1e-9
    assert qty * 5 <= 50.0 + 1e-9


def test_position_sizing_fails_closed_for_invalid_stop() -> None:
    assert max_position_size(10_000, 100, 100) == 0.0


def test_fractional_kelly_is_bounded_and_non_negative() -> None:
    value = kelly_fraction(0.6, 1.5, fraction=0.25, max_fraction=0.2)
    assert 0 <= value <= 0.2
    assert kelly_fraction(0.1, 0.5) == 0.0


def test_drawdown_gate_blocks_at_limit() -> None:
    state = drawdown_check(100, 90, max_drawdown_pct=10)
    assert state.valid and not state.allowed
    assert state.drawdown_pct == pytest.approx(10.0)


def test_cvar_requires_minimum_history() -> None:
    state = cvar_check([0.001] * 10, min_observations=30)
    assert not state.valid and not state.allowed
    assert state.reason == "insufficient_history"


def test_cvar_blocks_large_tail_losses() -> None:
    returns = [0.001] * 29 + [-0.10]
    state = cvar_check(returns, confidence=0.95, max_cvar_pct=2.0, min_observations=30)
    assert state.valid and not state.allowed
    assert state.cvar_pct is not None and state.cvar_pct > 2


def test_combined_risk_gate_never_allows_missing_history() -> None:
    result = risk_gate(
        equity=10_000, peak_equity=10_000, entry_price=100, stop_price=98,
        returns=[0.001] * 12,
    )
    assert not result.allowed
    assert result.quantity == 0
    assert any("insufficient_history" in reason for reason in result.reasons)


def test_indicators_return_finite_values() -> None:
    prices = [100 + i * 0.25 + (i % 4) for i in range(60)]
    assert len(ema(prices, 8)) == len(prices)
    assert 0 <= rsi(prices, 14)[-1] <= 100
    assert realized_volatility(prices, 20) >= 0
    ranges = atr([x + 1 for x in prices], [x - 1 for x in prices], prices, 14)
    assert ranges[-1] > 0


def _confirmed_candles(count: int = 60) -> list[dict[str, object]]:
    rows = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(count):
        close = 100.0 + i * 0.1
        rows.append({
            "open": close - 0.02, "high": close + 0.5, "low": close - 0.5,
            "close": close, "volume": 1000.0 + i,
            "timestamp": (start + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"),
            "confirmed": True,
        })
    return rows


def test_feature_snapshot_rejects_unconfirmed_candles() -> None:
    rows = _confirmed_candles()
    rows[-1]["confirmed"] = False
    with pytest.raises(ValueError, match="unconfirmed"):
        build_feature_snapshot(rows)


def test_feature_snapshot_uses_confirmed_candles() -> None:
    features = build_feature_snapshot(_confirmed_candles())
    assert features.close > 0
    assert 0 <= features.rsi <= 100
    assert features.atr > 0


def test_three_state_hmm_produces_normalized_filtered_posteriors() -> None:
    observations = np.concatenate([
        np.linspace(-0.02, -0.005, 50),
        np.linspace(-0.001, 0.001, 50),
        np.linspace(0.005, 0.02, 50),
    ])
    model = HMMEstimator(max_iter=30).fit(observations.tolist())
    posterior = model.predict_proba(observations[-20:].tolist())
    assert posterior.shape == (20, 3)
    assert np.allclose(posterior.sum(axis=1), 1.0, atol=1e-6)
    assert model.current_state(observations[-20:].tolist()).state_id in (0, 1, 2)


def test_regime_engine_fails_closed_on_missing_hmm_state() -> None:
    decision = RegimeEngine().classify(
        adx=30, ema_slope_pct=0.5, volatility=0.01,
        baseline_volatility=0.01, hidden_state=None,
    )
    assert decision.regime is Regime.UNKNOWN


def test_regime_engine_maps_extreme_volatility_to_crisis() -> None:
    decision = RegimeEngine().classify(
        adx=35, ema_slope_pct=0.5, volatility=0.04,
        baseline_volatility=0.01, hidden_state=HMMState(2, 0.01, 0.001, 0.9),
    )
    assert decision.regime is Regime.CRISIS


def _mtf_context() -> MultiTimeframeContext:
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return MultiTimeframeContext(
        TimeframeEvidence("4h", base, 1, 0.9, True),
        TimeframeEvidence("1h", base + timedelta(hours=1), 1, 0.8, True),
        TimeframeEvidence("15m", base + timedelta(hours=2), 1, 0.8, True),
        TimeframeEvidence("5m", base + timedelta(hours=3), 1, 0.9, True),
    )


def test_strategy_emits_candidate_only_when_all_timeframes_align() -> None:
    result = generate_trend_signal("BTCUSDT", _mtf_context(), Regime.TREND, 55)
    assert result.direction is SignalDirection.LONG
    assert result.outcome.name == "OK"
    assert "risk_gate_required" in result.reasons


def test_paper_broker_is_idempotent_and_charges_costs() -> None:
    broker = PaperBroker(10_000, fee_rate=0.001, slippage_bps=10)
    order = PaperOrder("order-1", "BTCUSDT", "buy", 1, 100, datetime(2026, 1, 1, tzinfo=timezone.utc))
    first = broker.submit(order)
    second = broker.submit(order)
    assert first == second
    assert first.fill_price > 100
    assert first.fee > 0
    assert len(broker.fills) == 1


def test_paper_broker_realizes_pnl_when_position_is_closed() -> None:
    broker = PaperBroker(10_000, fee_rate=0, slippage_bps=0)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    broker.submit(PaperOrder("open", "BTCUSDT", "buy", 1, 100, t0))
    fill = broker.submit(PaperOrder("close", "BTCUSDT", "sell", 1, 110, t0 + timedelta(minutes=5)))
    assert fill.realized_pnl == pytest.approx(10)
    assert broker.positions == ()


def test_backtest_executes_signal_at_next_bar_open() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = [
        BacktestBar("BTCUSDT", start, 100, 101, 99, 100, 1000),
        BacktestBar("BTCUSDT", start + timedelta(minutes=5), 105, 106, 104, 105, 1000),
        BacktestBar("BTCUSDT", start + timedelta(minutes=10), 110, 111, 109, 110, 1000),
    ]
    seen_lengths: list[int] = []
    def strategy(history: tuple[BacktestBar, ...]) -> BacktestIntent | None:
        seen_lengths.append(len(history))
        return BacktestIntent("buy", 1.0) if len(history) == 1 else None

    result = BacktestEngine(10_000, fee_rate=0, slippage_bps=0).run(bars, strategy)
    assert seen_lengths == [1, 2]
    assert result.fills[0].fill_price == 105
    assert result.final_equity == pytest.approx(10_005)
