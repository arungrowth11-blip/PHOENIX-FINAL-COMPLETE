"""Batch-3 Foundation Pass B tests for PHOENIX FINAL liquidity package.

See: liquidity/depth.py, liquidity/gates.py
"""
from __future__ import annotations

import dataclasses

import math

import pytest

from liquidity.depth import LiquidityProfile, effective_spread_from_metrics
from liquidity.gates import LiquidityState, liquidity_gate



# ---------------------------------------------------------------------------
# LiquidityProfile tests
# ---------------------------------------------------------------------------

def test_liquidity_profile_valid() -> None:
    """Valid profile constructs successfully with finite positive prices."""
    profile = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    assert profile.bid == 100.0
    assert profile.ask == 102.0
    assert profile.adv == 1_000_000.0


def test_liquidity_profile_missing_bid() -> None:
    """Missing bid → stored as None (fail-closed)."""
    profile = LiquidityProfile(bid=None, ask=102.0, adv=1_000_000.0)
    assert profile.bid is None
    assert profile.ask == 102.0


def test_liquidity_profile_missing_ask() -> None:
    """Missing ask → stored as None (fail-closed)."""
    profile = LiquidityProfile(bid=100.0, ask=None, adv=1_000_000.0)
    assert profile.ask is None
    assert profile.bid == 100.0


def test_liquidity_profile_missing_adv() -> None:
    """Missing adv → stored as None (default)."""
    profile = LiquidityProfile(bid=100.0, ask=102.0)
    assert profile.adv is None


def test_liquidity_profile_non_finite_bid() -> None:
    """Non-finite bid → stored as None."""
    profile = LiquidityProfile(bid=float("nan"), ask=102.0, adv=1_000_000.0)
    assert profile.bid is None


def test_liquidity_profile_non_finite_ask() -> None:
    """Non-finite ask → stored as None."""
    profile = LiquidityProfile(bid=100.0, ask=float("inf"), adv=1_000_000.0)
    assert profile.ask is None


def test_liquidity_profile_negative_bid() -> None:
    """Negative bid → stored as None."""
    profile = LiquidityProfile(bid=-100.0, ask=102.0, adv=1_000_000.0)
    assert profile.bid is None


def test_liquidity_profile_negative_ask() -> None:
    """Negative ask → stored as None."""
    profile = LiquidityProfile(bid=100.0, ask=-102.0, adv=1_000_000.0)
    assert profile.ask is None


def test_liquidity_profile_non_finite_adv() -> None:
    """Non-finite adv → stored as None."""
    profile = LiquidityProfile(bid=100.0, ask=102.0, adv=float("nan"))
    assert profile.adv is None


def test_liquidity_profile_negative_adv() -> None:
    """Negative adv → stored as None."""
    profile = LiquidityProfile(bid=100.0, ask=102.0, adv=-500.0)
    assert profile.adv is None


def test_liquidity_profile_immutable() -> None:
    """LiquidityProfile is frozen — mutation raises."""
    profile = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.bid = 99.0  # type: ignore[misc]


def test_liquidity_profile_eq() -> None:
    """LiquidityProfile supports equality."""
    p1 = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    p2 = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    p3 = LiquidityProfile(bid=99.0, ask=102.0, adv=1_000_000.0)
    assert p1 == p2
    assert p1 != p3


# ---------------------------------------------------------------------------
# effective_spread_from_metrics tests
# ---------------------------------------------------------------------------

def test_effective_spread_valid() -> None:
    """Valid bid/ask produces deterministic effective spread."""
    spread = effective_spread_from_metrics(100.0, 102.0)
    assert spread is not None
    assert spread > 0
    # spread = (ask - bid) / ((ask + bid) / 2) = 2 * 2 / 202 = 4/202 = 2/101 ≈ 0.0198
    expected = 2.0 / 101.0  # = 4.0 / 202.0 = 2 * (ask - bid) / (ask + bid)
    assert math.isclose(spread, expected, rel_tol=1e-15)


def test_effective_spread_deterministic() -> None:
    """Same inputs always produce same output."""
    s1 = effective_spread_from_metrics(100.0, 102.0)
    s2 = effective_spread_from_metrics(100.0, 102.0)
    assert s1 == s2


def test_effective_spread_missing_bid() -> None:
    """Missing bid → None (fail-closed)."""
    assert effective_spread_from_metrics(None, 102.0) is None


def test_effective_spread_missing_ask() -> None:
    """Missing ask → None (fail-closed)."""
    assert effective_spread_from_metrics(100.0, None) is None


def test_effective_spread_both_missing() -> None:
    """Both missing → None (fail-closed)."""
    assert effective_spread_from_metrics(None, None) is None


def test_effective_spread_non_finite_bid() -> None:
    """Non-finite bid → None."""
    assert effective_spread_from_metrics(float("nan"), 102.0) is None
    assert effective_spread_from_metrics(float("inf"), 102.0) is None


def test_effective_spread_non_finite_ask() -> None:
    """Non-finite ask → None."""
    assert effective_spread_from_metrics(100.0, float("nan")) is None
    assert effective_spread_from_metrics(100.0, float("inf")) is None


def test_effective_spread_non_positive_bid() -> None:
    """Non-positive bid → None."""
    assert effective_spread_from_metrics(0.0, 102.0) is None
    assert effective_spread_from_metrics(-100.0, 102.0) is None


def test_effective_spread_non_positive_ask() -> None:
    """Non-positive ask → None."""
    assert effective_spread_from_metrics(100.0, 0.0) is None
    assert effective_spread_from_metrics(100.0, -102.0) is None


def test_effective_spread_zero_bid() -> None:
    """Zero bid → None (fail-closed, no manufactured liquidity)."""
    assert effective_spread_from_metrics(0.0, 102.0) is None


def test_effective_spread_zero_ask() -> None:
    """Zero ask → None (fail-closed)."""
    assert effective_spread_from_metrics(100.0, 0.0) is None


def test_effective_spread_both_zero() -> None:
    """Both zero → None."""
    assert effective_spread_from_metrics(0.0, 0.0) is None


def test_effective_spread_clamp() -> None:
    """Spread > 1.0 is clamped to 1.0."""
    # Extremely wide spread → clamp
    result = effective_spread_from_metrics(1.0, 100.0)
    assert result is not None
    assert result <= 1.0


# ---------------------------------------------------------------------------
# LiquidityState tests
# ---------------------------------------------------------------------------

def test_liquidity_state_has_four_values() -> None:
    """LiquidityState has exactly four states."""
    assert LiquidityState.SATISFACTORY is not None
    assert LiquidityState.POOR is not None
    assert LiquidityState.INSUFFICIENT is not None
    assert LiquidityState.UNKNOWN is not None


def test_liquidity_state_ordering() -> None:
    """LiquidityState supports ordering (used by the gate)."""
    # UNKNOWN < INSUFFICIENT < POOR < SATISFACTORY
    assert LiquidityState.UNKNOWN < LiquidityState.INSUFFICIENT
    assert LiquidityState.INSUFFICIENT < LiquidityState.POOR
    assert LiquidityState.POOR < LiquidityState.SATISFACTORY
    assert LiquidityState.UNKNOWN < LiquidityState.POOR
    assert LiquidityState.UNKNOWN < LiquidityState.SATISFACTORY


def test_liquidity_state_label() -> None:
    """LiquidityState.label() returns human-readable string."""
    assert LiquidityState.label(LiquidityState.SATISFACTORY) == "satisfactory"
    assert LiquidityState.label(LiquidityState.POOR) == "poor"
    assert LiquidityState.label(LiquidityState.INSUFFICIENT) == "insufficient"
    assert LiquidityState.label(LiquidityState.UNKNOWN) == "unknown"


# ---------------------------------------------------------------------------
# liquidity_gate tests
# ---------------------------------------------------------------------------

def test_liquidity_gate_satisfactory() -> None:
    """Good liquidity → SATISFACTORY, full sizing permitted."""
    # spread = (101-100)/100.5 ≈ 0.00995 (0.995%) → POOR (above 0.5% threshold)
    # Use a tighter spread: bid=100, ask=100.1 → spread ≈ 0.001 (< 0.5%)
    profile = LiquidityProfile(bid=100.0, ask=100.1, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.SATISFACTORY


def test_liquidity_gate_poor() -> None:
    """Poor liquidity (spread >= 0.5%) → POOR, clamp sizing."""
    # spread = (105 - 100) / 102.5 ≈ 0.0488 (4.88%) → INSUFFICIENT
    # Let me use a spread just above 0.5%
    # bid=100, ask=100.5 → spread = 0.5/100.25 ≈ 0.00499 → just below 0.5%
    # bid=100, ask=101 → spread = 1/100.5 ≈ 0.00995 (0.995%) → POOR
    profile = LiquidityProfile(bid=100.0, ask=101.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.POOR


def test_liquidity_gate_insufficient() -> None:
    """Insufficient liquidity (spread >= 2%) → INSUFFICIENT, reject sizing."""
    # bid=100, ask=104 → spread = 4/102 ≈ 0.0392 (3.92%) → INSUFFICIENT
    profile = LiquidityProfile(bid=100.0, ask=104.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.INSUFFICIENT


def test_liquidity_gate_missing_data_unknown() -> None:
    """Missing bid/ask → UNKNOWN, never permissive."""
    profile = LiquidityProfile(bid=None, ask=None, adv=None)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_missing_bid_unknown() -> None:
    """Missing bid → UNKNOWN."""
    profile = LiquidityProfile(bid=None, ask=100.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_missing_ask_unknown() -> None:
    """Missing ask → UNKNOWN."""
    profile = LiquidityProfile(bid=100.0, ask=None, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_non_finite_bid_unknown() -> None:
    """Non-finite bid → UNKNOWN."""
    profile = LiquidityProfile(bid=float("nan"), ask=100.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_non_finite_ask_unknown() -> None:
    """Non-finite ask → UNKNOWN."""
    profile = LiquidityProfile(bid=100.0, ask=float("inf"), adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_zero_bid_unknown() -> None:
    """Zero bid → UNKNOWN (fail-closed)."""
    profile = LiquidityProfile(bid=0.0, ask=100.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_zero_ask_unknown() -> None:
    """Zero ask → UNKNOWN (fail-closed)."""
    profile = LiquidityProfile(bid=100.0, ask=0.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_reverse_spread_unknown() -> None:
    """Ask < bid (reverse spread) → UNKNOWN (fail-closed)."""
    profile = LiquidityProfile(bid=105.0, ask=100.0, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.UNKNOWN


def test_liquidity_gate_deterministic() -> None:
    """Same profile always produces same state."""
    profile = LiquidityProfile(bid=100.0, ask=101.0, adv=1_000_000.0)
    states = [liquidity_gate(profile) for _ in range(10)]
    assert all(s is LiquidityState.POOR for s in states)


def test_liquidity_gate_with_adv() -> None:
    """Profile with ADV still gates on bid/ask spread."""
    profile = LiquidityProfile(bid=100.0, ask=101.0, adv=500_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.POOR


def test_liquidity_gate_sat_with_high_adv() -> None:
    """High ADV alone does not override poor bid/ask."""
    profile = LiquidityProfile(bid=100.0, ask=101.0, adv=10_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.POOR  # spread still matters


def test_liquidity_gate_fail_closed_never_permissive() -> None:
    """Gate never returns SATISFACTORY when liquidity evidence is missing."""
    # No bid at all
    assert liquidity_gate(LiquidityProfile(bid=None, ask=None, adv=None)) is not LiquidityState.SATISFACTORY
    # Missing ask
    assert liquidity_gate(LiquidityProfile(bid=100.0, ask=None, adv=None)) is not LiquidityState.SATISFACTORY
    # Missing bid
    assert liquidity_gate(LiquidityProfile(bid=None, ask=100.0, adv=None)) is not LiquidityState.SATISFACTORY


# --- Edge cases ---

def test_effective_spread_identical_bid_ask() -> None:
    """Identical bid and ask → spread 0.0 ( SATISFACTORY gate result)."""
    spread = effective_spread_from_metrics(100.0, 100.0)
    assert spread == 0.0


def test_liquidity_gate_tight_spread_satisfactory() -> None:
    """Very tight spread → SATISFACTORY."""
    # spread = 0 → SATISFACTORY
    profile = LiquidityProfile(bid=100.0, ask=100.001, adv=1_000_000.0)
    state = liquidity_gate(profile)
    assert state is LiquidityState.SATISFACTORY


def test_liquidity_profile_eq_order_independent() -> None:
    """LiquidityProfile equality is order-independent."""
    p1 = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    p2 = LiquidityProfile(adv=1_000_000.0, bid=100.0, ask=102.0)
    assert p1 == p2  # frozen dataclass is order-independent


def test_liquidity_profile_repr() -> None:
    """LiquidityProfile has a useful repr."""
    profile = LiquidityProfile(bid=100.0, ask=102.0, adv=1_000_000.0)
    repr_str = repr(profile)
    assert "LiquidityProfile" in repr_str
    assert "bid=100.0" in repr_str or "bid=100" in repr_str
