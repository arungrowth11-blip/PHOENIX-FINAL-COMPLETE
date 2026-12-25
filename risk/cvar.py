"""Historical Conditional Value-at-Risk (expected shortfall) gate."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True, slots=True)
class CVaRState:
    valid: bool
    allowed: bool
    confidence: float
    observations: int
    var_pct: float | None
    cvar_pct: float | None
    limit_pct: float
    reason: str


def cvar_check(
    returns: Sequence[float],
    confidence: float = 0.95,
    max_cvar_pct: float = 3.0,
    min_observations: int = 30,
) -> CVaRState:
    """Estimate tail loss from decimal returns (e.g. -0.02 means -2%).

    The worst ceil((1-confidence)*N) observations form the empirical tail.
    Missing, short, or non-finite samples fail closed.
    """
    n = len(returns)
    if not (math.isfinite(confidence) and 0.5 < confidence < 1.0):
        return CVaRState(False, False, confidence, n, None, None, max_cvar_pct, "invalid_confidence")
    if not (math.isfinite(max_cvar_pct) and 0 < max_cvar_pct <= 100):
        return CVaRState(False, False, confidence, n, None, None, max_cvar_pct, "invalid_limit")
    if min_observations < 2 or n < min_observations:
        return CVaRState(False, False, confidence, n, None, None, max_cvar_pct, "insufficient_history")
    values = [float(x) for x in returns]
    if not all(math.isfinite(x) for x in values):
        return CVaRState(False, False, confidence, n, None, None, max_cvar_pct, "non_finite_returns")
    losses_pct = sorted((-x * 100.0 for x in values), reverse=True)
    tail_count = max(1, math.ceil((1.0 - confidence) * n))
    tail = losses_pct[:tail_count]
    var_pct = max(0.0, losses_pct[tail_count - 1])
    cvar_pct = max(0.0, math.fsum(tail) / len(tail))
    allowed = cvar_pct <= max_cvar_pct
    reason = "within_limit" if allowed else "cvar_limit_reached"
    return CVaRState(True, allowed, confidence, n, var_pct, cvar_pct, max_cvar_pct, reason)
