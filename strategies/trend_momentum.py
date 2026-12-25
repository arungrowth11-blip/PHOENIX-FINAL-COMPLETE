"""Conservative multi-timeframe trend/momentum signal candidate."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from core.outcomes import Outcome
from features.multi_timeframe import MultiTimeframeContext
from regime.regime_engine import Regime


class SignalDirection(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    FLAT = "FLAT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class StrategySignal:
    symbol: str
    direction: SignalDirection
    confidence: float
    outcome: Outcome
    regime: Regime
    reasons: tuple[str, ...]


def generate_trend_signal(
    symbol: str,
    context: MultiTimeframeContext,
    regime: Regime,
    rsi_15m: float,
    min_confidence: float = 0.65,
) -> StrategySignal:
    """Generate a candidate only when all four confirmed timeframes align."""
    if not symbol.strip() or not 0 < min_confidence < 1:
        return StrategySignal(symbol, SignalDirection.UNKNOWN, 0.0, Outcome.UNKNOWN, Regime.UNKNOWN, ("invalid_input",))
    if not 0 <= rsi_15m <= 100:
        return StrategySignal(symbol, SignalDirection.UNKNOWN, 0.0, Outcome.UNKNOWN, Regime.UNKNOWN, ("invalid_rsi",))
    if regime in {Regime.UNKNOWN, Regime.CRISIS, Regime.HIGH_VOLATILITY, Regime.CHOP}:
        return StrategySignal(symbol, SignalDirection.FLAT, 0.0, Outcome.STALE, regime, ("regime_blocks_entry",))

    evidence = (context.four_hour, context.one_hour, context.fifteen_minute, context.five_minute)
    biases = [item.bias for item in evidence]
    if 0 in biases or len(set(biases)) != 1:
        return StrategySignal(symbol, SignalDirection.FLAT, 0.0, Outcome.STALE, regime, ("timeframes_not_aligned",))
    direction = SignalDirection.LONG if biases[0] > 0 else SignalDirection.SHORT
    if direction is SignalDirection.LONG and rsi_15m >= 75:
        return StrategySignal(symbol, SignalDirection.FLAT, 0.0, Outcome.STALE, regime, ("long_momentum_overextended",))
    if direction is SignalDirection.SHORT and rsi_15m <= 25:
        return StrategySignal(symbol, SignalDirection.FLAT, 0.0, Outcome.STALE, regime, ("short_momentum_overextended",))

    strength = sum(item.strength for item in evidence) / len(evidence)
    regime_weight = 1.0 if regime in {Regime.TREND, Regime.BREAKOUT} else 0.8
    confidence = min(1.0, strength * regime_weight)
    if confidence < min_confidence:
        return StrategySignal(symbol, SignalDirection.FLAT, confidence, Outcome.STALE, regime, ("confidence_below_threshold",))
    return StrategySignal(symbol, direction, confidence, Outcome.OK, regime, ("confirmed_mtf_alignment", "risk_gate_required"))
