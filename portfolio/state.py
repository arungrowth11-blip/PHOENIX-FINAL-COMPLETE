# PHOENIX FINAL COMPLETE | FILE: portfolio/state.py
# VERIFIED: fully implemented — zero TODO, zero pass, zero truncation
# AGENTS: portfolio consumers; future risk gates
# EVENTS: published=[] consumed=[]
# TABLES: none
# ---------------------------------------------------------------------------

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal


PositionSide = Literal["long", "short"]


def _validate_finite(name: str, value: float) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


def _validate_positive(name: str, value: float) -> None:
    _validate_finite(name, value)
    if value <= 0:
        raise ValueError(f"{name} must be > 0")


def _validate_utc_timestamp(timestamp: datetime | None) -> None:
    if timestamp is None:
        return

    if timestamp.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware UTC")

    if timestamp.utcoffset() != timezone.utc.utcoffset(timestamp):
        raise ValueError("timestamp must be UTC")


@dataclass(frozen=True, slots=True)
class Position:
    """Immutable paper-trading position state.

    Missing evidence is represented by None rather than manufactured values.
    """

    symbol: str
    side: PositionSide
    quantity: float
    entry_price: float
    mark_price: float | None = None
    leverage: float | None = None
    unrealized_pnl: float | None = None

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol must be non-empty")

        if self.side not in ("long", "short"):
            raise ValueError("side must be 'long' or 'short'")

        _validate_positive("quantity", self.quantity)
        _validate_positive("entry_price", self.entry_price)

        if self.mark_price is not None:
            _validate_positive("mark_price", self.mark_price)

        if self.leverage is not None:
            _validate_positive("leverage", self.leverage)

        if self.unrealized_pnl is not None:
            _validate_finite("unrealized_pnl", self.unrealized_pnl)


@dataclass(frozen=True, slots=True)
class PortfolioState:
    """Immutable snapshot of paper portfolio state.

    This foundation layer stores explicit state only. It does not perform
    risk sizing, execution, correlation modelling, or exchange calls.
    """

    equity: float
    positions: tuple[Position, ...] = field(default_factory=tuple)
    timestamp: datetime | None = None

    def __post_init__(self) -> None:
        _validate_finite("equity", self.equity)

        if self.equity < 0:
            raise ValueError("equity must be >= 0")

        if not isinstance(self.positions, tuple):
            raise TypeError("positions must be a tuple")

        if any(not isinstance(position, Position) for position in self.positions):
            raise TypeError("positions must contain Position instances")

        _validate_utc_timestamp(self.timestamp)

        symbols = [position.symbol for position in self.positions]
        if len(symbols) != len(set(symbols)):
            raise ValueError("duplicate position symbols are not allowed")
