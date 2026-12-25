from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


def _validate_optional_positive(name: str, value: Optional[float]) -> None:
    if value is None:
        return
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if value <= 0:
        raise ValueError(f"{name} must be > 0")


def _validate_optional_non_negative(name: str, value: Optional[float]) -> None:
    if value is None:
        return
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if value < 0:
        raise ValueError(f"{name} must be >= 0")


@dataclass(frozen=True, slots=True)
class OrderBookMetrics:
    """Immutable best-level order-book measurements.

    Prices are explicit positive quote prices. Sizes are explicit
    non-negative quantities. Missing values remain None and are never
    manufactured.
    """

    bid: Optional[float] = None
    ask: Optional[float] = None
    bid_size: Optional[float] = None
    ask_size: Optional[float] = None

    def __post_init__(self) -> None:
        _validate_optional_positive("bid", self.bid)
        _validate_optional_positive("ask", self.ask)
        _validate_optional_non_negative("bid_size", self.bid_size)
        _validate_optional_non_negative("ask_size", self.ask_size)


def spread_estimate(metrics: OrderBookMetrics) -> Optional[float]:
    """Return relative bid/ask spread from explicit best quotes.

    Formula:
        2 * (ask - bid) / (ask + bid)

    Returns None when required quote evidence is unavailable or invalid.
    Crossed/reversed quotes (ask < bid) fail closed.
    No arbitrary clamping is applied.
    """

    if not isinstance(metrics, OrderBookMetrics):
        return None

    bid = metrics.bid
    ask = metrics.ask

    if bid is None or ask is None:
        return None

    if not math.isfinite(bid) or not math.isfinite(ask):
        return None

    if bid <= 0 or ask <= 0:
        return None

    if ask < bid:
        return None

    denominator = ask + bid
    if not math.isfinite(denominator) or denominator <= 0:
        return None

    spread = 2.0 * (ask - bid) / denominator

    if not math.isfinite(spread) or spread < 0:
        return None

    return spread
