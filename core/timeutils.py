# timeutils.py — UTC and monotonic time utilities
# ---------------------------------------------------------------------------
# Provides UTC timestamps, monotonic interval measurement, and a
# process-relative wall-clock drift detector.

import time
from datetime import datetime, timezone
from typing import Optional, Tuple


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def monotonic_now() -> float:
    """Return the monotonic clock value in seconds."""
    return time.monotonic()


# ---------------------------------------------------------------------------
# Process-relative clock-drift baseline
# ---------------------------------------------------------------------------

_wall_clock_epoch: Optional[float] = None
_monotonic_baseline: Optional[float] = None
_baseline_offset: Optional[float] = None


def _init_baseline() -> None:
    """Initialise the wall-clock/monotonic baseline exactly once."""
    global _wall_clock_epoch
    global _monotonic_baseline
    global _baseline_offset

    if _baseline_offset is not None:
        return

    wall_clock = utc_now().timestamp()
    monotonic = monotonic_now()

    _wall_clock_epoch = wall_clock
    _monotonic_baseline = monotonic
    _baseline_offset = wall_clock - monotonic


def drift_check(
    max_allowed_seconds: float = 5.0,
) -> Tuple[float, bool]:
    """Check wall-clock drift relative to the monotonic clock.

    The two clocks have unrelated origins. Therefore drift is measured by
    comparing the current wall-clock/monotonic offset with the process
    baseline captured by _init_baseline().

    Returns
    -------
    tuple[float, bool]
        (drift_seconds, is_stale)
    """
    if max_allowed_seconds < 0:
        raise ValueError("max_allowed_seconds must be non-negative")

    _init_baseline()

    baseline = _baseline_offset
    if baseline is None:
        return float("inf"), True

    current_wall_clock = utc_now().timestamp()
    current_monotonic = monotonic_now()
    current_offset = current_wall_clock - current_monotonic

    drift = abs(current_offset - baseline)
    is_stale = drift > max_allowed_seconds

    return drift, is_stale


class NextAction:
    """Permitted next-actions in the fail-closed decision contract."""

    TRADE = "TRADE"
    WAIT = "WAIT"
    CASH = "CASH"
    UNKNOWN = "UNKNOWN"

    _labels = {
        TRADE: "trade",
        WAIT: "wait",
        CASH: "cash",
        UNKNOWN: "unknown",
    }

    @classmethod
    def label(cls, action: str) -> str:
        """Return a human-readable label for an action."""
        return cls._labels.get(action, "unknown")
