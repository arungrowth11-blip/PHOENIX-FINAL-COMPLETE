# liquidity — Liquidity metrics and enforcement gates
# ---------------------------------------------------------------------------
# Provides liquidity estimation from order-book spreads and ADV.
# Liquidation gates enforce hard clamps on position sizing.
# No manufacture of missing data; UNKNOWN when liquidity unavail.

from .depth import LiquidityProfile, effective_spread_from_metrics
from .gates import liquidity_gate, LiquidityState

__all__ = ["LiquidityProfile", "effective_spread_from_metrics",
           "liquidity_gate", "LiquidityState"]
