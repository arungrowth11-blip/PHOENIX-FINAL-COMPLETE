from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Optional

from microstructure.order_book import OrderBookMetrics

Side = Literal["buy", "sell"]


@dataclass(frozen=True, slots=True)
class PriceImpactModel:
    """Immutable request model for a top-of-book impact estimate.

    The estimate is valid only when the requested order fits inside the
    explicitly supplied visible size at the best executable price.
    """

    side: Side
    order_size: float

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell"):
            raise ValueError("side must be 'buy' or 'sell'")

        if not math.isfinite(self.order_size):
            raise ValueError("order_size must be finite")

        if self.order_size <= 0:
            raise ValueError("order_size must be > 0")


def price_impact_estimate(
    model: PriceImpactModel,
    metrics: OrderBookMetrics,
) -> Optional[float]:
    """Estimate top-of-book price impact as a relative price deviation.

    For a buy, the executable best price is the ask.
    For a sell, the executable best price is the bid.

    The estimate is:
        abs(execution_price - mid_price) / mid_price

    It is returned only when the order fits inside the corresponding
    explicitly supplied best-level size. Missing or insufficient depth
    returns None because deeper-book evidence is unavailable.

    No arbitrary clamping is performed.
    """

    if not isinstance(model, PriceImpactModel):
        return None

    if not isinstance(metrics, OrderBookMetrics):
        return None

    bid = metrics.bid
    ask = metrics.ask

    if bid is None or ask is None:
        return None

    if not math.isfinite(bid) or not math.isfinite(ask):
        return None

    if bid <= 0 or ask <= 0 or ask < bid:
        return None

    if model.side == "buy":
        execution_price = ask
        available_size = metrics.ask_size
    else:
        execution_price = bid
        available_size = metrics.bid_size

    if execution_price is None or available_size is None:
        return None

    if not math.isfinite(execution_price) or not math.isfinite(available_size):
        return None

    if execution_price <= 0 or available_size <= 0:
        return None

    if model.order_size > available_size:
        return None

    mid_price = (bid + ask) / 2.0

    if not math.isfinite(mid_price) or mid_price <= 0:
        return None

    impact = abs(execution_price - mid_price) / mid_price

    if not math.isfinite(impact) or impact < 0:
        return None

    return impact
