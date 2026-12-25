# exchange/timestamp.py — Server time and timestamp validation
# ---------------------------------------------------------------------------
# Fail-closed:
# - missing/untrusted exchange time -> unavailable
# - malformed timestamps -> invalid
# - canonical internal timestamps are UTC epoch seconds
#
# Clock drift is delegated to core.timeutils, which compares wall-clock
# and monotonic baselines correctly.

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional, Tuple

from core.timeutils import drift_check as core_drift_check
from core.timeutils import utc_now


MAX_CLOCK_DRIFT_SECONDS: float = 5.0
SERVER_TIME_STALE_TIMEOUT: float = 300.0


class ClockDriftResult:
    """Result of the PHOENIX clock-drift gate."""

    __slots__ = (
        "drift_seconds",
        "is_within_threshold",
        "is_stale",
    )

    def __init__(
        self,
        drift_seconds: float,
        is_within_threshold: bool,
        is_stale: bool,
    ) -> None:
        self.drift_seconds = drift_seconds
        self.is_within_threshold = is_within_threshold
        self.is_stale = is_stale

    def __repr__(self) -> str:
        return (
            f"ClockDriftResult("
            f"drift={self.drift_seconds:.6f}s, "
            f"within_threshold={self.is_within_threshold}, "
            f"stale={self.is_stale})"
        )


def check_clock_drift(
    max_allowed_seconds: float = MAX_CLOCK_DRIFT_SECONDS,
) -> ClockDriftResult:
    """Check PHOENIX wall-clock/monotonic drift safely."""
    if max_allowed_seconds < 0:
        raise ValueError("max_allowed_seconds must be >= 0")

    drift_seconds, is_stale = core_drift_check(
        max_allowed_seconds=max_allowed_seconds
    )

    return ClockDriftResult(
        drift_seconds=float(drift_seconds),
        is_within_threshold=not is_stale,
        is_stale=bool(is_stale),
    )


def _normalize_epoch_seconds(ts: float) -> float:
    """Normalize seconds or millisecond epoch into seconds."""
    if isinstance(ts, bool):
        raise ValueError("boolean timestamp is invalid")

    value = float(ts)

    if not math.isfinite(value):
        raise ValueError("timestamp must be finite")

    if value < 0:
        raise ValueError("timestamp must be non-negative")

    if value >= 1e12:
        value /= 1000.0

    if not math.isfinite(value):
        raise ValueError("normalized timestamp is invalid")

    return value


def server_time_epoch(
    server_timestamp: Optional[float] = None,
) -> Tuple[Optional[float], bool]:
    """Normalize a trusted exchange server timestamp.

    A missing server timestamp fails closed as (None, False).
    Local wall-clock time is never substituted for missing exchange time.
    """
    if server_timestamp is None:
        return None, False

    try:
        epoch = _normalize_epoch_seconds(server_timestamp)
    except (TypeError, ValueError):
        return None, False

    age = abs(utc_now().timestamp() - epoch)
    is_fresh = age <= SERVER_TIME_STALE_TIMEOUT

    return epoch, is_fresh


def validate_timestamp_iso8601(
    ts_str: str,
) -> Tuple[bool, Optional[float]]:
    """Validate and normalize an ISO-8601 UTC timestamp."""
    if not isinstance(ts_str, str) or not ts_str.strip():
        return False, None

    value = ts_str.strip()

    try:
        if not value.upper().endswith("Z") and "+" not in value:
            return False, None

        dt = datetime.fromisoformat(value)

        if dt.tzinfo is None:
            return False, None

        offset = dt.utcoffset()

        if offset is None or offset.total_seconds() != 0:
            return False, None

        epoch = dt.astimezone(timezone.utc).timestamp()
        return True, _normalize_epoch_seconds(epoch)

    except (TypeError, ValueError, OverflowError):
        return False, None


def timestamp_to_epoch(
    ts_str: str,
    max_age_seconds: float = 3600.0,
) -> Tuple[Optional[float], bool]:
    """Convert an ISO-8601 UTC timestamp to epoch seconds.

    Freshness is evaluated separately from structural timestamp validity.
    """
    if max_age_seconds < 0:
        raise ValueError("max_age_seconds must be >= 0")

    valid, epoch = validate_timestamp_iso8601(ts_str)

    if not valid or epoch is None:
        return None, False

    age = abs(utc_now().timestamp() - epoch)
    is_fresh = age <= max_age_seconds

    return epoch, is_fresh
