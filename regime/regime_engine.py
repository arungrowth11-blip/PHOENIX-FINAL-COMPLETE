"""Rule-based mapping from 3-state HMM plus market evidence to six regimes."""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Sequence

from .hmm_estimator import HMMState


class Regime(str, Enum):
    CRISIS = "CRISIS"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    CHOP = "CHOP"
    MEAN_REVERSION = "MEAN_REVERSION"
    BREAKOUT = "BREAKOUT"
    TREND = "TREND"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class RegimeDecision:
    regime: Regime
    confidence: float
    hidden_state: int | None
    reason: str


class RegimeEngine:
    """Combine hidden return state with explicit ADX/slope/volatility rules."""

    def __init__(
        self,
        adx_trend_threshold: float = 25.0,
        adx_range_threshold: float = 18.0,
        high_volatility_multiple: float = 2.0,
        crisis_volatility_multiple: float = 3.0,
    ) -> None:
        if not (0 < adx_range_threshold < adx_trend_threshold):
            raise ValueError("ADX thresholds are inconsistent")
        if not (1 < high_volatility_multiple < crisis_volatility_multiple):
            raise ValueError("volatility multipliers are inconsistent")
        self.adx_trend_threshold = adx_trend_threshold
        self.adx_range_threshold = adx_range_threshold
        self.high_volatility_multiple = high_volatility_multiple
        self.crisis_volatility_multiple = crisis_volatility_multiple

    def classify(
        self,
        *,
        adx: float,
        ema_slope_pct: float,
        volatility: float,
        baseline_volatility: float,
        hidden_state: HMMState | None,
        breakout_confirmed: bool = False,
    ) -> RegimeDecision:
        values = (adx, ema_slope_pct, volatility, baseline_volatility)
        if not all(math.isfinite(v) for v in values):
            return RegimeDecision(Regime.UNKNOWN, 0.0, None, "non_finite_market_evidence")
        if adx < 0 or volatility < 0 or baseline_volatility <= 0 or hidden_state is None:
            return RegimeDecision(Regime.UNKNOWN, 0.0, None, "missing_or_invalid_market_evidence")
        if not 0 <= hidden_state.state_id <= 2 or not 0 <= hidden_state.posterior <= 1:
            return RegimeDecision(Regime.UNKNOWN, 0.0, None, "invalid_hidden_state")

        ratio = volatility / baseline_volatility
        confidence = float(hidden_state.posterior)
        state_id = hidden_state.state_id

        if ratio >= self.crisis_volatility_multiple:
            return RegimeDecision(Regime.CRISIS, confidence, state_id, "extreme_volatility")
        if ratio >= self.high_volatility_multiple:
            return RegimeDecision(Regime.HIGH_VOLATILITY, confidence, state_id, "volatility_expansion")
        if adx < self.adx_range_threshold:
            if abs(ema_slope_pct) >= 0.15 and state_id in (0, 2):
                return RegimeDecision(Regime.MEAN_REVERSION, confidence, state_id, "weak_trend_with_directional_extreme")
            return RegimeDecision(Regime.CHOP, confidence, state_id, "weak_trend_strength")
        if breakout_confirmed and ratio > 1.0:
            return RegimeDecision(Regime.BREAKOUT, confidence, state_id, "confirmed_range_expansion")
        if adx >= self.adx_trend_threshold and abs(ema_slope_pct) > 0:
            return RegimeDecision(Regime.TREND, confidence, state_id, "trend_strength_confirmed")
        return RegimeDecision(Regime.CHOP, confidence, state_id, "trend_not_confirmed")
