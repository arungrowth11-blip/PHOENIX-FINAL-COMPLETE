"""Deterministic paper-only linear-perpetual ledger.

No exchange client, credentials, network access, live-order method, or
automatic paper-to-live switch exists in this module. Margin, funding,
liquidation, and maintenance-margin modelling are deliberately out of
scope and must be added before the simulator is used for performance claims.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal


OrderSide = Literal["buy", "sell"]
PositionSide = Literal["long", "short"]


@dataclass(frozen=True, slots=True)
class PaperOrder:
    order_id: str
    symbol: str
    side: OrderSide
    quantity: float
    reference_price: float
    timestamp: datetime

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.symbol.strip():
            raise ValueError("order_id and symbol are required")
        if self.side not in ("buy", "sell"):
            raise ValueError("side must be buy or sell")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("quantity must be finite and positive")
        if not math.isfinite(self.reference_price) or self.reference_price <= 0:
            raise ValueError("reference_price must be finite and positive")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timezone.utc.utcoffset(self.timestamp):
            raise ValueError("timestamp must be timezone-aware UTC")


@dataclass(frozen=True, slots=True)
class PaperFill:
    order_id: str
    symbol: str
    side: OrderSide
    quantity: float
    fill_price: float
    fee: float
    realized_pnl: float
    status: str = "FILLED"


@dataclass(frozen=True, slots=True)
class PaperPosition:
    symbol: str
    side: PositionSide
    quantity: float
    entry_price: float


class PaperBroker:
    """Idempotent, fee/slippage-aware paper ledger for linear contracts."""

    PAPER_ONLY = True

    def __init__(
        self,
        initial_equity: float,
        fee_rate: float = 0.0004,
        slippage_bps: float = 1.0,
    ) -> None:
        if not math.isfinite(initial_equity) or initial_equity <= 0:
            raise ValueError("initial_equity must be positive and finite")
        if not math.isfinite(fee_rate) or not 0 <= fee_rate < 0.05:
            raise ValueError("fee_rate must be in [0, 0.05)")
        if not math.isfinite(slippage_bps) or not 0 <= slippage_bps <= 500:
            raise ValueError("slippage_bps must be in [0, 500]")
        self.cash_equity = float(initial_equity)
        self.fee_rate = fee_rate
        self.slippage_bps = slippage_bps
        self._fills: dict[str, PaperFill] = {}
        self._positions: dict[str, PaperPosition] = {}

    @property
    def fills(self) -> tuple[PaperFill, ...]:
        return tuple(self._fills.values())

    @property
    def positions(self) -> tuple[PaperPosition, ...]:
        return tuple(self._positions.values())

    def submit(self, order: PaperOrder) -> PaperFill:
        """Fill once; repeated order IDs return the original fill unchanged."""
        if order.order_id in self._fills:
            return self._fills[order.order_id]
        direction = 1.0 if order.side == "buy" else -1.0
        fill_price = order.reference_price * (1.0 + direction * self.slippage_bps / 10000.0)
        notional = fill_price * order.quantity
        fee = notional * self.fee_rate
        incoming_side: PositionSide = "long" if order.side == "buy" else "short"
        existing = self._positions.get(order.symbol)
        remaining = order.quantity
        realized = 0.0

        if existing is None:
            self._positions[order.symbol] = PaperPosition(order.symbol, incoming_side, remaining, fill_price)
        elif existing.side == incoming_side:
            total = existing.quantity + remaining
            average = (existing.quantity * existing.entry_price + remaining * fill_price) / total
            self._positions[order.symbol] = PaperPosition(order.symbol, incoming_side, total, average)
        else:
            closed = min(existing.quantity, remaining)
            sign = 1.0 if existing.side == "long" else -1.0
            realized = (fill_price - existing.entry_price) * closed * sign
            remaining -= closed
            if existing.quantity > closed:
                self._positions[order.symbol] = PaperPosition(
                    order.symbol, existing.side, existing.quantity - closed, existing.entry_price
                )
            elif remaining > 0:
                self._positions[order.symbol] = PaperPosition(order.symbol, incoming_side, remaining, fill_price)
            else:
                self._positions.pop(order.symbol, None)

        self.cash_equity += realized - fee
        fill = PaperFill(order.order_id, order.symbol, order.side, order.quantity, fill_price, fee, realized)
        self._fills[order.order_id] = fill
        return fill

    def mark_to_market(self, mark_prices: dict[str, float]) -> float | None:
        """Return equity only when every open position has a valid mark."""
        unrealized = 0.0
        for position in self._positions.values():
            price = mark_prices.get(position.symbol)
            if price is None or not math.isfinite(price) or price <= 0:
                return None
            sign = 1.0 if position.side == "long" else -1.0
            unrealized += (price - position.entry_price) * position.quantity * sign
        equity = self.cash_equity + unrealized
        return equity if math.isfinite(equity) else None
