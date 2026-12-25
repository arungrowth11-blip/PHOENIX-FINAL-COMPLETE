# liquidity/gates.py — Liquidity state enum and hard risk gate
# ---------------------------------------------------------------------------
# Fail-closed: unknown or unavailable liquidity never approves new risk.
# The gate is deterministic, independent of exchange/network code, and
# consistent with the operating rule: OK→TRADE, STALE/UNKNOWN→WAIT/UNKNOWN.
# ---------------------------------------------------------------------------

from __future__ import annotations

from enum import Enum

from liquidity.depth import effective_spread_from_metrics, LiquidityProfile

#: Human-readable labels for liquidity states.
_LIQUIDITY_STATE_LABELS = {
    "SATISFACTORY": "satisfactory",
    "POOR": "poor",
    "INSUFFICIENT": "insufficient",
    "UNKNOWN": "unknown",
}


# ---------------------------------------------------------------------------
# LiquidityState
# ---------------------------------------------------------------------------
#
# Explicit enum describing the liquidity condition as determined by the
# liquidity gate.  Each state maps to an operating rule action:
#
#   SATISFACTORY → allow full position sizing (→ TRADE)
#   POOR         → clamp position size (reduce by liquidity factor)
#   INSUFFICIENT → reject new risk (→ WAIT / UNKNOWN)
#   UNKNOWN      → fail closed, no new risk approved
# ---------------------------------------------------------------------------


class LiquidityState(Enum):
    """Explicit liquidity state enum.

    Use liquidity_gate() to determine the current state from a
    LiquidityProfile.  The gate is a deterministic hard risk barrier:
    unknown or unavailable liquidity never approves new risk.
    """

    #: Liquidities are healthy; full position sizing is permitted.
    SATISFACTORY = 3

    #: Liquidities are weakened; position size must be reduced.
    POOR = 2

    #: Liquidities are insufficient; no new risk may be taken.
    INSUFFICIENT = 1

    #: Liquidity data is unavailable or invalid; fail closed.
    UNKNOWN = 0

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, LiquidityState):
            return NotImplemented
        return self.value < other.value

    def __le__(self, other: object) -> bool:
        if not isinstance(other, LiquidityState):
            return NotImplemented
        return self.value <= other.value

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, LiquidityState):
            return NotImplemented
        return self.value > other.value

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, LiquidityState):
            return NotImplemented
        return self.value >= other.value

    @classmethod
    def label(cls, state: "LiquidityState") -> str:
        return _LIQUIDITY_STATE_LABELS[state.name]


# ---------------------------------------------------------------------------
# liquidity_gate
# ---------------------------------------------------------------------------
#
# Deterministic hard risk gate that evaluates a LiquidityProfile and
# returns a LiquidityState.
#
# Rules (order of priority, fail-closed):
#
#   1. If required liquidity evidence (bid/ask) is missing or invalid →
#      LiquidityState.UNKNOWN  (never permissive)
#
#   2. If effective spread exceeds the "insufficient" threshold →
#      LiquidityState.INSUFFICIENT  (reject new risk)
#
#   3. If effective spread exceeds the "poor" threshold but is below
#      the "insufficient" threshold → LiquidityState.POOR  (clamp sizing)
#
#   4. Otherwise → LiquidityState.SATISFACTORY  (full sizing permitted)
#
# The spread thresholds are deterministic constants:
#   POOR_THRESHOLD:  effective spread >= 0.005  (0.5%)
#   INSUFFICIENT_THRESHOLD:  effective spread >= 0.02  (2.0%)
#
# The gate does NOT depend on exchange code, network state, or time.
# It only uses the data contained in the LiquidityProfile.
# ---------------------------------------------------------------------------

#: Threshold: effective spread above this (inclusive) → POOR clamping.
POOR_THRESHOLD: float = 0.005  # 0.5%

#: Threshold: effective spread above this (inclusive) → INSUFFICIENT rejection.
INSUFFICIENT_THRESHOLD: float = 0.02  # 2.0%


def liquidity_gate(profile: LiquidityProfile) -> LiquidityState:
    """Determine the liquidity state from a LiquidityProfile.

    A deterministic hard risk gate.  Fail-closed: missing, invalid, or
    non-finite liquidity evidence always degrades to a non-permissive
    state.

    Parameters
    ----------
    profile : LiquidityProfile
        The liquidity metrics to evaluate.

    Returns
    -------
    LiquidityState
        One of SATISFACTORY, POOR, INSUFFICIENT, or UNKNOWN.
    """
    # --- Step 1: Compute effective spread ---
    spread = effective_spread_from_metrics(profile.bid, profile.ask)

    # --- Step 2: Fail closed when spread cannot be determined ---
    # If bid/ask are missing, non-finite, or non-positive, the spread is
    # unavailable → UNKNOWN (never permissive).
    if spread is None:
        return LiquidityState.UNKNOWN

    # --- Step 3: Evaluate thresholds (deterministic, no exchange dependency) ---
    if spread >= INSUFFICIENT_THRESHOLD:
        return LiquidityState.INSUFFICIENT

    if spread >= POOR_THRESHOLD:
        return LiquidityState.POOR

    # --- Step 4: Satisfactory liquidity ---
    return LiquidityState.SATISFACTORY
