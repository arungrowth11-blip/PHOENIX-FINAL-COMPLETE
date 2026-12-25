"""Combined deterministic pre-trade risk gate."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from risk.capital import max_position_size
from risk.cvar import CVaRState, cvar_check
from risk.drawdown import DrawdownState, drawdown_check


@dataclass(frozen=True, slots=True)
class RiskGateResult:
    allowed: bool
    quantity: float
    reasons: tuple[str, ...]
    drawdown: DrawdownState
    cvar: CVaRState


def risk_gate(
    *,
    equity: float,
    peak_equity: float,
    entry_price: float,
    stop_price: float,
    returns: Sequence[float],
    risk_per_trade_pct: float = 0.5,
    max_position_pct: float = 5.0,
    max_drawdown_pct: float = 10.0,
    max_cvar_pct: float = 3.0,
    cvar_confidence: float = 0.95,
    max_leverage: float = 1.0,
) -> RiskGateResult:
    """Permit sizing only when both drawdown and tail-risk evidence are valid."""
    dd = drawdown_check(peak_equity, equity, max_drawdown_pct)
    cv = cvar_check(returns, cvar_confidence, max_cvar_pct)
    reasons: list[str] = []
    if not dd.valid or not dd.allowed:
        reasons.append("drawdown:" + dd.reason)
    if not cv.valid or not cv.allowed:
        reasons.append("cvar:" + cv.reason)
    quantity = 0.0
    if not reasons:
        quantity = max_position_size(
            equity, entry_price, stop_price,
            risk_per_trade_pct, max_position_pct, max_leverage,
        )
        if quantity <= 0:
            reasons.append("position_size_unavailable")
    return RiskGateResult(not reasons, quantity, tuple(reasons), dd, cv)
