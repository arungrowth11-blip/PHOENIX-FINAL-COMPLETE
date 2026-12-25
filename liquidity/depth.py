# liquidity/depth.py — Liquidity profile and effective spread calculation
# ---------------------------------------------------------------------------
# Fail-closed: missing, non-finite, or invalid inputs never produce a
# plausible liquidity value. Unknown data → None (caller treats as UNKNOWN).
# No manufacture of USDT liquidity from unrelated quantities.
#
# Public API:
#   LiquidityProfile          – frozen, typed container of measurable
#                               liquidity inputs.
#   effective_spread_from_metrics()
#                             – deterministic effective spread from bid/ask,
#                               fails closed when inputs are unavailable or
#                               invalid.

from __future__ import annotations

import math
from typing import Optional
from dataclasses import dataclass


# ---------------------------------------------------------------------------
# LiquidityProfile
# ---------------------------------------------------------------------------
#
# A typed, immutable container of measurable liquidity inputs already
# supported by the repository.  Only bid, ask, and ADV (average daily
# volume) are stored — no inferred or manufactured fields.
#
# Invariants (enforced on construction):
#   * bid and ask, when present, must be finite, positive floats.
#   * adv, when present, must be finite and non-negative.
#   * Any non-finite, missing, or out-of-range value causes the field
#     to be stored as None rather than a "best guess" value.
# ---------------------------------------------------------------------------

@dataclass(frozen=True, eq=True)
class LiquidityProfile:
    """Frozen, typed container of measurable liquidity inputs."""

    bid: Optional[float] = None
    """Best bid price. None when unavailable or invalid."""

    ask: Optional[float] = None
    """Best ask price. None when unavailable or invalid."""

    adv: Optional[float] = None
    """Average daily volume in USDT. None when unavailable or invalid.
       Non-negative: negative values are stored as None."""

    def __post_init__(self) -> None:
        # Validate and Normalize bid
        if self.bid is not None:
            if not math.isfinite(float(self.bid)):
                object.__setattr__(self, "bid", None)
            elif float(self.bid) <= 0:
                object.__setattr__(self, "bid", None)

        # Validate and Normalize ask
        if self.ask is not None:
            if not math.isfinite(float(self.ask)):
                object.__setattr__(self, "ask", None)
            elif float(self.ask) <= 0:
                object.__setattr__(self, "ask", None)

        # Validate and Normalize adv
        if self.adv is not None:
            if not math.isfinite(float(self.adv)):
                object.__setattr__(self, "adv", None)
            elif float(self.adv) < 0:
                object.__setattr__(self, "adv", None)


# ---------------------------------------------------------------------------
# effective_spread_from_metrics
# ---------------------------------------------------------------------------
#
# Computes the effective percentage spread from bid and ask prices.
#
# Formula:  spread_pct = (ask - bid) / mid, where mid = (ask + bid) / 2
#          which simplifies to: 2 * (ask - bid) / (ask + bid)
#
# Returns the spread as a float in [0, 1] representing a percentage.
# - Returns None when bid or ask is missing, non-finite, or non-positive
#   (fail-closed: never manufactures a spread).
# - The result is deterministic for the same inputs.
#
# Note: This function does NOT infer USDT liquidity from unrelated native
# base-asset quantities. It only uses the bid and ask directly supplied.
#
# Related to LiquidityProfile: typically called as
#   spread = effective_spread_from_metrics(profile.bid, profile.ask)
# ---------------------------------------------------------------------------

def effective_spread_from_metrics(
    bid: Optional[float],
    ask: Optional[float],
) -> Optional[float]:
    """Return the effective percentage spread from bid and ask.

    Fail-closed: returns None when bid or ask is missing, non-finite,
    or non-positive.  The caller should treat None as UNKNOWN per the
    operating rule.

    The effective spread is defined as:

        spread_pct = (ask - bid) / ((ask + bid) / 2)

    which is equivalent to:

        spread_pct = 2 * (ask - bid) / (ask + bid)

    Returns
    -------
    Optional[float]
        Effective spread in [0, 1] (e.g. 0.001 = 0.1%), or None if inputs
        are unavailable or invalid.
    """
    # Missing inputs → fail closed
    if bid is None or ask is None:
        return None

    # Non-finite values → fail closed
    if not math.isfinite(bid) or not math.isfinite(ask):
        return None

    # Non-positive prices → fail closed (no manufactured liquidity)
    bid_f = float(bid)
    ask_f = float(ask)
    if bid_f <= 0 or ask_f <= 0:
        return None

    # Compute effective spread
    mid = (bid_f + ask_f) / 2.0
    if mid == 0:
        return None

    spread_pct = (ask_f - bid_f) / mid  # = 2 * (ask - bid) / (ask + bid)

    # Clamp to [0, 1] for numerical safety; should naturally fall in this
    # range for positive bids/asks but guard against floating surprises.
    if spread_pct < 0:
        return None
    if spread_pct > 1.0:
        spread_pct = 1.0

    return spread_pct
