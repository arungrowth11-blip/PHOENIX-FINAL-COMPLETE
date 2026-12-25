"""Peak-to-current drawdown gate."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DrawdownState:
    valid: bool
    allowed: bool
    drawdown_pct: float | None
    limit_pct: float
    reason: str


def drawdown_check(
    peak_equity: float,
    current_equity: float,
    max_drawdown_pct: float = 10.0,
) -> DrawdownState:
    """Block new risk when peak-to-current drawdown reaches the limit."""
    values = (peak_equity, current_equity, max_drawdown_pct)
    if not all(math.isfinite(v) for v in values):
        return DrawdownState(False, False, None, max_drawdown_pct, "non_finite_input")
    if peak_equity <= 0 or current_equity < 0 or not 0 < max_drawdown_pct <= 100:
        return DrawdownState(False, False, None, max_drawdown_pct, "invalid_input")
    dd = max(0.0, (peak_equity - current_equity) / peak_equity * 100.0)
    allowed = dd < max_drawdown_pct
    reason = "within_limit" if allowed else "drawdown_limit_reached"
    return DrawdownState(True, allowed, dd, max_drawdown_pct, reason)
