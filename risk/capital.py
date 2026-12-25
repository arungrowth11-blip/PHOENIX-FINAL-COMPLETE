"""Deterministic, fail-closed position sizing primitives.

All percentages are expressed in percentage points (1.0 means 1%).
This module never submits orders and never contacts an exchange.
"""
from __future__ import annotations

import math


def kelly_fraction(
    win_probability: float,
    win_loss_ratio: float,
    fraction: float = 0.25,
    max_fraction: float = 0.25,
) -> float:
    """Return bounded fractional Kelly; invalid evidence returns zero."""
    values = (win_probability, win_loss_ratio, fraction, max_fraction)
    if not all(math.isfinite(v) for v in values):
        return 0.0
    if not (0.0 < win_probability < 1.0 and win_loss_ratio > 0.0):
        return 0.0
    if not (0.0 < fraction <= 1.0 and 0.0 < max_fraction <= 1.0):
        return 0.0
    raw = win_probability - (1.0 - win_probability) / win_loss_ratio
    return min(max(raw * fraction, 0.0), max_fraction)


def max_position_size(
    equity: float,
    entry_price: float,
    stop_price: float,
    risk_pct: float = 0.5,
    max_position_pct: float = 5.0,
    max_leverage: float = 1.0,
    fee_rate: float = 0.0,
) -> float:
    """Return maximum base-asset quantity under risk and notional caps.

    Stop distance determines the risk budget. The notional cap is applied
    independently. Invalid or incomplete inputs return 0.0 (no trade).
    """
    values = (equity, entry_price, stop_price, risk_pct,
              max_position_pct, max_leverage, fee_rate)
    if not all(math.isfinite(v) for v in values):
        return 0.0
    if equity <= 0 or entry_price <= 0 or stop_price <= 0:
        return 0.0
    if entry_price == stop_price:
        return 0.0
    if not (0 < risk_pct <= 100 and 0 < max_position_pct <= 100):
        return 0.0
    if not (0 < max_leverage <= 5 and 0 <= fee_rate < 0.05):
        return 0.0

    risk_per_unit = abs(entry_price - stop_price) + (2.0 * entry_price * fee_rate)
    if risk_per_unit <= 0 or not math.isfinite(risk_per_unit):
        return 0.0
    risk_budget = equity * risk_pct / 100.0
    notional_cap = equity * max_position_pct / 100.0 * max_leverage
    by_risk = risk_budget / risk_per_unit
    by_notional = notional_cap / entry_price
    quantity = min(by_risk, by_notional)
    return quantity if math.isfinite(quantity) and quantity > 0 else 0.0
