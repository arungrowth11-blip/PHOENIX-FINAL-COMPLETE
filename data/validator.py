# data/validator.py — PHOENIX FINAL deterministic data validation
# ---------------------------------------------------------------------------
# Side-effect-free validation for ticker, OHLCV, and open-interest data.
# Fail-closed: malformed, missing, or unavailable data never becomes a trade.

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from core.outcomes import Outcome


def _is_finite(value: Any) -> bool:
    """Return True only for finite real numeric values."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _is_positive(value: Any) -> bool:
    return _is_finite(value) and float(value) > 0.0


def _is_non_negative(value: Any) -> bool:
    return _is_finite(value) and float(value) >= 0.0


def _parse_timestamp(value: Any) -> Optional[float]:
    """
    Convert a numeric epoch or ISO-8601 UTC timestamp to epoch seconds.

    Returns None for malformed/naive timestamps.
    """
    if isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return None
        return float(value)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None

        try:
            normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
            parsed = datetime.fromisoformat(normalized)

            # PHOENIX timestamps must be timezone-aware.
            if parsed.tzinfo is None:
                return None

            return parsed.astimezone(timezone.utc).timestamp()
        except (TypeError, ValueError, OverflowError):
            return None

    return None


def _extract_price(raw: Mapping[str, Any]) -> Any:
    """
    Extract the first explicitly supplied canonical price field.

    Presence is checked rather than truthiness so malformed zero/negative
    values are not silently skipped in favor of another field.
    """
    for key in ("mark_price", "last", "price", "mid_price"):
        if key in raw:
            return raw[key]
    return None


def validate_ticker(raw: Optional[Mapping[str, Any]]) -> Outcome:
    """
    Validate canonical ticker data.

    None or an explicit error response means DATA_UNAVAILABLE.
    Malformed/missing price means UNKNOWN.
    """
    if raw is None:
        return Outcome.DATA_UNAVAILABLE

    if not isinstance(raw, Mapping):
        return Outcome.UNKNOWN

    if raw.get("error"):
        return Outcome.DATA_UNAVAILABLE

    price = _extract_price(raw)

    if price is None:
        return Outcome.UNKNOWN

    if not _is_positive(price):
        return Outcome.UNKNOWN

    return Outcome.OK


def validate_ohlcv(raw: Any) -> Outcome:
    """
    Validate a complete OHLCV batch.

    Validation includes:
    - required OHLCV fields
    - finite numeric values
    - positive prices
    - valid OHLC relationships
    - non-negative volume
    - duplicate timestamp rejection
    - out-of-order timestamp rejection
    - non-positive interval rejection

    Historical candle age alone never produces STALE.
    Freshness belongs to a separate freshness/confirmation layer.
    """
    if not isinstance(raw, list):
        return Outcome.UNKNOWN

    if not raw:
        return Outcome.UNKNOWN

    seen_timestamps: set[float] = set()
    previous_timestamp: Optional[float] = None

    for row in raw:
        if not isinstance(row, Mapping):
            return Outcome.UNKNOWN

        open_ = row.get("open")
        high_ = row.get("high")
        low_ = row.get("low")
        close_ = row.get("close")
        volume_ = row.get("volume")

        if (
            open_ is None
            or high_ is None
            or low_ is None
            or close_ is None
            or volume_ is None
        ):
            return Outcome.UNKNOWN

        if not all(
            _is_finite(value)
            for value in (open_, high_, low_, close_, volume_)
        ):
            return Outcome.UNKNOWN

        if not all(
            _is_positive(value)
            for value in (open_, high_, low_, close_)
        ):
            return Outcome.UNKNOWN

        if not _is_non_negative(volume_):
            return Outcome.UNKNOWN

        if float(high_) < max(float(open_), float(close_)):
            return Outcome.UNKNOWN

        if float(low_) > min(float(open_), float(close_)):
            return Outcome.UNKNOWN

        if float(high_) < float(low_):
            return Outcome.UNKNOWN

        # Support both canonical timestamp and exchange open_time.
        timestamp_value = (
            row.get("timestamp")
            if "timestamp" in row
            else row.get("open_time")
        )

        if timestamp_value is not None:
            timestamp = _parse_timestamp(timestamp_value)

            if timestamp is None:
                return Outcome.UNKNOWN

            if timestamp in seen_timestamps:
                return Outcome.UNKNOWN

            if (
                previous_timestamp is not None
                and timestamp <= previous_timestamp
            ):
                return Outcome.UNKNOWN

            seen_timestamps.add(timestamp)
            previous_timestamp = timestamp

    return Outcome.OK


def _extract_oi_values(raw: Mapping[str, Any]) -> tuple[Any, Any]:
    return (
        raw.get("open_interest_native"),
        raw.get("open_interest_usdt"),
    )


def validate_open_interest(
    raw: Optional[Mapping[str, Any]],
) -> Outcome:
    """
    Validate open-interest data without inferring units.

    No conversion between native and USDT OI is performed.
    """
    if raw is None:
        return Outcome.DATA_UNAVAILABLE

    if not isinstance(raw, Mapping):
        return Outcome.UNKNOWN

    if raw.get("error"):
        return Outcome.DATA_UNAVAILABLE

    oi_native, oi_usdt = _extract_oi_values(raw)

    if oi_native is None and oi_usdt is None:
        return Outcome.DATA_UNAVAILABLE

    # If a supplied field is present, it must be numerically valid.
    if oi_native is not None:
        if not _is_non_negative(oi_native):
            return Outcome.UNKNOWN

    if oi_usdt is not None:
        if not _is_non_negative(oi_usdt):
            return Outcome.UNKNOWN

    return Outcome.OK
