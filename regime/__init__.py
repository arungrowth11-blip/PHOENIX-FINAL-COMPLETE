# regime — 3-state Gaussian HMM + ADX/EMA/volatility → 6 operational regimes
# ---------------------------------------------------------------------------
# Design intention (from AGENTS.md):
#   - 3-state Gaussian HMM for hidden-state estimation
#   - ADX / EMA slope / volatility / market rules
#   - Rule-based mapping into six operational regimes:
#
#   CRISIS
#   HIGH_VOLATILITY
#   CHOP
#   MEAN_REVERSION
#   BREAKOUT
#   TREND
#
# The distinction must remain explicit in code and documentation.
# Never describe the system as a six-state HMM.

from .regime_engine import RegimeEngine, Regime
from .hmm_estimator import HHMEstimator, HMMState

__all__ = ["RegimeEngine", "Regime", "HHMEstimator", "HMMState"]