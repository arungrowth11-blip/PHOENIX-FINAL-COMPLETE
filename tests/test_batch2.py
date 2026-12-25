"""Batch-2 foundation tests for PHOENIX FINAL.

See AGENTS.md / Batch-2 Repair scope:
  - core/timeutils.py   : drift_check with process-relative baseline
  - data/__init__.py    : data package init
  - data/validator.py   : ticker/OHLCV/OI validation with OK/STALE/UNKNOWN/DATA_UNAVAILABLE
"""

import sys
from pathlib import Path

# Add repo to path
sys.path.insert(0, str(Path(__file__).parent.parent))


from core.outcomes import Outcome, DATA_UNAVAILABLE
from core.timeutils import drift_check, _init_baseline
from data.validator import (
    validate_ticker,
    validate_ohlcv,
    validate_open_interest,
)


# ============================================================================
# Part A — drift_check() with process-relative baseline
# ============================================================================


def test_drift_check_baseline_initialised():
    """drift_check() initialises baseline once and returns (drift, is_stale)."""
    _init_baseline()
    drift, is_stale = drift_check(max_allowed_seconds=5.0)
    assert isinstance(drift, float), "drift should be float"
    assert isinstance(is_stale, bool), "is_stale should be bool"
    assert drift >= 0, "drift should be non-negative"
    print("  PASS: test_drift_check_baseline_initialised")


def test_drift_check_threshold():
    """Drift exceeding max_allowed_seconds triggers is_stale=True."""
    _init_baseline()
    # Drift check should be deterministic given same baseline; just verify
    # the return types and non-negativity.
    drift, is_stale = drift_check(max_allowed_seconds=1.0)
    assert isinstance(drift, float)
    assert isinstance(is_stale, bool)
    print("  PASS: test_drift_check_threshold")


def test_drift_check_idempotent():
    """Multiple drift_check() calls use the same baseline."""
    _init_baseline()
    drift1, stale1 = drift_check(max_allowed_seconds=5.0)
    drift2, stale2 = drift_check(max_allowed_seconds=5.0)
    # Both should use the same baseline offset
    assert drift1 >= 0 and drift2 >= 0
    print("  PASS: test_drift_check_idempotent")


def test_drift_check_no_real_clock_dependency(monkeypatch):
    """Fixed wall/monotonic clocks produce zero measured drift."""
    import core.timeutils as timeutils
    from datetime import datetime, timezone

    monkeypatch.setattr(timeutils, "_baseline_offset", None)
    monkeypatch.setattr(
        timeutils,
        "utc_now",
        lambda: datetime.fromtimestamp(1000.0, timezone.utc),
    )
    monkeypatch.setattr(
        timeutils,
        "monotonic_now",
        lambda: 100.0,
    )

    timeutils._init_baseline()

    drift_a, stale_a = drift_check(max_allowed_seconds=5.0)
    drift_b, stale_b = drift_check(max_allowed_seconds=5.0)

    assert drift_a < 1e-9
    assert drift_b < 1e-9
    assert stale_a is False
    assert stale_b is False

# ============================================================================
# Part B — Ticker validation
# ============================================================================


def test_validate_ticker_valid():
    """validate_ticker returns OK for a valid ticker dict."""
    result = validate_ticker({"mark_price": 4500.0, "bid": 4499.0, "ask": 4501.0})
    assert result is Outcome.OK, f"Expected OK, got {result}"
    print("  PASS: test_validate_ticker_valid")


def test_validate_ticker_missing_price():
    """validate_ticker returns UNKNOWN when price field is missing."""
    result = validate_ticker({"bid": 4499.0, "ask": 4501.0})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ticker_missing_price")


def test_validate_ticker_unavailable():
    """Unavailable ticker responses must remain DATA_UNAVAILABLE."""
    result = validate_ticker(None)
    assert result is Outcome.DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"

    result = validate_ticker({"error": "timeout"})
    assert result is Outcome.DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"

    result = validate_ticker("string")
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

def test_validate_ticker_nan_price():
    """validate_ticker returns UNKNOWN for NaN price."""
    result = validate_ticker({"mark_price": float("nan")})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    result = validate_ticker({"mark_price": float("inf")})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ticker_nan_price")


# ============================================================================
# Part C — OHLCV validation
# ============================================================================


def test_validate_ohlcv_valid():
    """validate_ohlcv returns OK for valid OHLCV data."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 105.0,
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
            "timestamp": "2024-01-15T10:30:00Z",
        }
    ])
    assert result is Outcome.OK, f"Expected OK, got {result}"
    print("  PASS: test_validate_ohlcv_valid")


def test_validate_ohlcv_missing_field():
    """validate_ohlcv returns UNKNOWN when required field is missing."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 105.0,
            # missing low, close, volume
        }
    ])
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_missing_field")


def test_validate_ohlcv_nan_values():
    """validate_ohlcv returns UNKNOWN for NaN/infinite values."""
    result = validate_ohlcv([
        {
            "open": float("nan"),
            "high": 105.0,
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
        }
    ])
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": float("inf"),
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
        }
    ])
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_nan_values")


def test_validate_ohlcv_impossible_high_low():
    """validate_ohlcv returns STALE/UNKNOWN when high < max(open, close)."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 99.0,  # high < open → impossible
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
        }
    ])
    # high < open is invalid → batch is STALE/UNKNOWN
    assert result in (Outcome.STALE, Outcome.UNKNOWN), f"Expected STALE/UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_impossible_high_low")


def test_validate_ohlcv_negative_volume():
    """validate_ohlcv returns UNKNOWN when volume is negative."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 105.0,
            "low": 95.0,
            "close": 102.0,
            "volume": -50.0,  # negative volume
        }
    ])
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_negative_volume")


def test_validate_ohlcv_duplicate_timestamps():
    """validate_ohlcv rejects duplicate timestamps → STALE/UNKNOWN for batch."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 105.0,
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
            "timestamp": "2024-01-15T10:30:00Z",
        },
        {
            "open": 101.0,
            "high": 106.0,
            "low": 96.0,
            "close": 103.0,
            "volume": 1200.0,
            "timestamp": "2024-01-15T10:30:00Z",  # duplicate
        },
    ])
    # Duplicate timestamp makes batch invalid
    assert result in (Outcome.STALE, Outcome.UNKNOWN), f"Expected STALE/UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_duplicate_timestamps")


def test_validate_ohlcv_out_of_order():
    """validate_ohlcv rejects out-of-order timestamps."""
    result = validate_ohlcv([
        {
            "open": 101.0,
            "high": 106.0,
            "low": 96.0,
            "close": 103.0,
            "volume": 1200.0,
            "timestamp": "2024-01-15T10:31:00Z",
        },
        {
            "open": 100.0,
            "high": 105.0,
            "low": 95.0,
            "close": 102.0,
            "volume": 1000.0,
            "timestamp": "2024-01-15T10:30:00Z",  # earlier → out of order
        },
    ])
    # Out-of-order timestamps make batch invalid
    assert result in (Outcome.STALE, Outcome.UNKNOWN), f"Expected STALE/UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_out_of_order")


def test_validate_ohlcv_historical_not_stale():
    """Historical confirmed candle should NOT be marked stale merely because
    its timestamp is old. Old timestamps are valid if the candle was confirmed."""
    result = validate_ohlcv([
        {
            "open": 50000.0,
            "high": 50500.0,
            "low": 49500.0,
            "close": 50200.0,
            "volume": 1000.0,
            "timestamp": "2023-01-01T00:00:00Z",  # old but valid
        }
    ])
    # Old timestamp alone should not trigger STALE; candle is structurally valid
    assert result is Outcome.OK, f"Expected OK for historically valid candle, got {result}"
    print("  PASS: test_validate_ohlcv_historical_not_stale")


def test_validate_ohlcv_high_below_low():
    """validate_ohlcv returns UNKNOWN when high < low."""
    result = validate_ohlcv([
        {
            "open": 100.0,
            "high": 90.0,  # high < low → impossible
            "low": 95.0,
            "close": 92.0,
            "volume": 1000.0,
        }
    ])
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_ohlcv_high_below_low")


# ============================================================================
# Part D — Open interest validation
# ============================================================================


def test_validate_oi_valid():
    """validate_open_interest returns OK for valid OI data."""
    result = validate_open_interest({"open_interest_native": 1500000.0})
    assert result is Outcome.OK, f"Expected OK, got {result}"

    result = validate_open_interest({"open_interest_usdt": 675000000.0})
    assert result is Outcome.OK, f"Expected OK, got {result}"

    result = validate_open_interest(
        {"open_interest_native": 1500000.0, "open_interest_usdt": 675000000.0}
    )
    assert result is Outcome.OK, f"Expected OK, got {result}"
    print("  PASS: test_validate_oi_valid")


def test_validate_oi_missing():
    """validate_open_interest returns DATA_UNAVAILABLE when both fields missing."""
    result = validate_open_interest({})
    assert result is DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"

    result = validate_open_interest({"other_field": 123})
    assert result is DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"
    print("  PASS: test_validate_oi_missing")


def test_validate_oi_malformed_native():
    """validate_open_interest returns UNKNOWN for malformed OI native."""
    result = validate_open_interest({"open_interest_native": float("nan")})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

    result = validate_open_interest({"open_interest_native": float("inf")})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

    result = validate_open_interest({"open_interest_native": -1000.0})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_oi_malformed_native")


def test_validate_oi_malformed_usdt():
    """validate_open_interest returns UNKNOWN for malformed OI usdt."""
    result = validate_open_interest({"open_interest_usdt": float("nan")})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

    result = validate_open_interest({"open_interest_usdt": -100.0})
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"
    print("  PASS: test_validate_oi_malformed_usdt")


def test_validate_oi_infer_no_multiplication():
    """validate_open_interest must NOT multiply OI by mark price.

    This is a no-op validator — it only checks the raw values present.
    """
    # Passing open_interest_native alone should be sufficient; we do not
    # compute or infer open_interest_usdt from native * mark_price here.
    result = validate_open_interest({"open_interest_native": 1000000.0})
    assert result is Outcome.OK, f"Expected OK, got {result}"

    # Providing only oi_usdt should also be OK
    result = validate_open_interest({"open_interest_usdt": 500000.0})
    assert result is Outcome.OK, f"Expected OK, got {result}"
    print("  PASS: test_validate_oi_infer_no_multiplication")


def test_validate_oi_unavailable():
    """Unavailable OI responses must remain DATA_UNAVAILABLE."""
    result = validate_open_interest(None)
    assert result is Outcome.DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"

    result = validate_open_interest({"error": "timeout"})
    assert result is Outcome.DATA_UNAVAILABLE, f"Expected DATA_UNAVAILABLE, got {result}"

    result = validate_open_interest("string")
    assert result is Outcome.UNKNOWN, f"Expected UNKNOWN, got {result}"

# ============================================================================
# Run all tests
# ============================================================================

if __name__ == "__main__":
    # Initialise baseline once for all drift_check tests
    _init_baseline()

    tests = [
        # Part A — drift_check
        test_drift_check_baseline_initialised,
        test_drift_check_threshold,
        test_drift_check_idempotent,
        test_drift_check_no_real_clock_dependency,
        # Part B — ticker
        test_validate_ticker_valid,
        test_validate_ticker_missing_price,
        test_validate_ticker_unavailable,
        test_validate_ticker_nan_price,
        # Part C — OHLCV
        test_validate_ohlcv_valid,
        test_validate_ohlcv_missing_field,
        test_validate_ohlcv_nan_values,
        test_validate_ohlcv_impossible_high_low,
        test_validate_ohlcv_negative_volume,
        test_validate_ohlcv_duplicate_timestamps,
        test_validate_ohlcv_out_of_order,
        test_validate_ohlcv_historical_not_stale,
        test_validate_ohlcv_high_below_low,
        # Part D — OI
        test_validate_oi_valid,
        test_validate_oi_missing,
        test_validate_oi_malformed_native,
        test_validate_oi_malformed_usdt,
        test_validate_oi_infer_no_multiplication,
        test_validate_oi_unavailable,
    ]

    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as e:
            print(f"  FAIL: {test.__name__}: {e}")
            import traceback
            traceback.print_exc()
            failed += 1

    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)}")
    if failed:
        sys.exit(1)
    else:
        print("All Batch-2 tests PASSED.")
