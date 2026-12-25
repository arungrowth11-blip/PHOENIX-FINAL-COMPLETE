# PHOENIX FINAL COMPLETE | FILE: portfolio/metrics.py
# VERIFIED: fully implemented — zero TODO, zero pass, zero truncation
# AGENTS: portfolio consumers; future risk gates
# EVENTS: published=[] consumed=[]
# TABLES: none
# ---------------------------------------------------------------------------

from __future__ import annotations

import math
from dataclasses import dataclass

from .state import PortfolioState


@dataclass(frozen=True, slots=True)
class PortfolioMetrics:
    """Deterministic position-tracking metrics for a paper portfolio.

    Exposure metrics require explicit mark prices for every open position.
    Unrealized PnL metrics require explicit unrealized PnL for every open
    position. Missing evidence remains None and is never manufactured.
    """

    position_count: int
    long_notional: float | None
    short_notional: float | None
    gross_notional: float | None
    net_notional: float | None
    gross_exposure_pct: float | None
    net_exposure_pct: float | None
    unrealized_pnl: float | None
    unrealized_pnl_pct: float | None


def _finite_or_none(value: float | None) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def portfolio_metrics(state: PortfolioState) -> PortfolioMetrics | None:
    """Return deterministic position-tracking metrics for a portfolio state.

    Returns None when the supplied object is not a PortfolioState.

    Exposure calculations use explicit current mark prices and current
    position quantities. Unrealized PnL calculations use only explicit
    Position.unrealized_pnl values. Missing evidence produces None rather
    than a manufactured zero.

    Position notional:
        quantity * mark_price

    Long notional:
        sum(long position notionals)

    Short notional:
        sum(short position notionals)

    Gross notional:
        long_notional + short_notional

    Net notional:
        long_notional - short_notional

    Exposure percentages:
        notional / equity * 100

    PnL percentage:
        unrealized_pnl / equity * 100
    """
    if not isinstance(state, PortfolioState):
        return None

    positions = state.positions
    position_count = len(positions)
    gross_exposure_pct: float | None = None
    net_exposure_pct: float | None = None
    unrealized_pnl: float | None = None

    if position_count == 0:
        unrealized_pnl = 0.0
        unrealized_pnl_pct = 0.0 if state.equity > 0 else None

        return PortfolioMetrics(
            position_count=0,
            long_notional=0.0,
            short_notional=0.0,
            gross_notional=0.0,
            net_notional=0.0,
            gross_exposure_pct=0.0 if state.equity > 0 else None,
            net_exposure_pct=0.0 if state.equity > 0 else None,
            unrealized_pnl=unrealized_pnl,
            unrealized_pnl_pct=unrealized_pnl_pct,
        )

    mark_values: list[float] = []

    for position in positions:
        if position.mark_price is None:
            mark_values = []
            break

        notional = position.quantity * position.mark_price
        if not math.isfinite(notional) or notional < 0:
            mark_values = []
            break

        mark_values.append(float(notional))

    if len(mark_values) == position_count:
        long_values = [
            value
            for position, value in zip(positions, mark_values, strict=True)
            if position.side == "long"
        ]
        short_values = [
            value
            for position, value in zip(positions, mark_values, strict=True)
            if position.side == "short"
        ]

        long_notional = math.fsum(long_values)
        short_notional = math.fsum(short_values)
        gross_notional = long_notional + short_notional
        net_notional = long_notional - short_notional

        if state.equity > 0:
            gross_exposure_pct = gross_notional / state.equity * 100.0
            net_exposure_pct = net_notional / state.equity * 100.0

            if not math.isfinite(gross_exposure_pct):
                gross_exposure_pct = None
            if not math.isfinite(net_exposure_pct):
                net_exposure_pct = None
        else:
            gross_exposure_pct = None
            net_exposure_pct = None
    else:
        long_notional = None
        short_notional = None
        gross_notional = None
        net_notional = None
        gross_exposure_pct = None
        net_exposure_pct = None

    pnl_values = [
        _finite_or_none(position.unrealized_pnl) for position in positions
    ]

    if all(value is not None for value in pnl_values):
        unrealized_pnl = math.fsum(value for value in pnl_values if value is not None)

        if state.equity > 0:
            unrealized_pnl_pct = unrealized_pnl / state.equity * 100.0
            if not math.isfinite(unrealized_pnl_pct):
                unrealized_pnl_pct = None
        else:
            unrealized_pnl_pct = None
    else:
        unrealized_pnl = None
        unrealized_pnl_pct = None

    return PortfolioMetrics(
        position_count=position_count,
        long_notional=long_notional,
        short_notional=short_notional,
        gross_notional=gross_notional,
        net_notional=net_notional,
        gross_exposure_pct=gross_exposure_pct,
        net_exposure_pct=net_exposure_pct,
        unrealized_pnl=unrealized_pnl,
        unrealized_pnl_pct=unrealized_pnl_pct,
    )
