# exchange/candles.py — Candle loading, confirmation, and validation
# ---------------------------------------------------------------------------
# Fail-closed:
# - malformed OHLCV -> rejected
# - duplicate/out-of-order candles -> rejected
# - forming candles -> not confirmed
#
# Historical age alone does NOT make a structurally valid candle stale.
# Confirmation requires trusted exchange time:
#
#     close_time <= trusted_exchange_time - confirmation_buffer_seconds
#
# All canonical timestamps are UTC epoch seconds.

from __future__ import annotations

import math
import threading
import time
from typing import Any, Dict, List, Optional, Tuple


CANDLE_MAX_AGE: float = 300.0
MAX_CANDLE_DRIFT: float = 10.0
DEFAULT_CONFIRMATION_BUFFER_SECONDS: float = 5.0


def _number(value: Any) -> Optional[float]:
    """Return a finite float or None."""
    if isinstance(value, bool):
        return None

    try:
        result = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(result):
        return None

    return result


def _epoch_seconds(value: Any) -> Optional[float]:
    """Normalize epoch seconds or milliseconds into epoch seconds."""
    result = _number(value)

    if result is None or result < 0:
        return None

    if result >= 1_000_000_000_000:
        result /= 1000.0

    if not math.isfinite(result):
        return None

    return result


class Candle:
    """Canonical OHLCV candle representation."""

    __slots__ = (
        "open_time",
        "close_time",
        "open",
        "high",
        "low",
        "close",
        "volume",
    )

    def __init__(
        self,
        open_time: float,
        close_time: float,
        open: float,
        high: float,
        low: float,
        close: float,
        volume: float,
    ) -> None:
        self.open_time = open_time
        self.close_time = close_time
        self.open = open
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume

    @property
    def age_seconds(self) -> float:
        """Informational age only; not a trading/staleness gate."""
        return max(0.0, time.time() - self.open_time)

    @property
    def is_fresh(self) -> bool:
        """Informational freshness only.

        This property must not be used as the candle confirmation gate.
        """
        return self.age_seconds < CANDLE_MAX_AGE

    @property
    def is_stale(self) -> bool:
        """Informational age flag only, not a trade gate."""
        return not self.is_fresh

    def validate_ohlc(self) -> bool:
        """Validate OHLC relationships and numeric positivity."""
        prices = (
            self.open,
            self.high,
            self.low,
            self.close,
        )

        if any(not math.isfinite(value) or value <= 0 for value in prices):
            return False

        if not math.isfinite(self.volume) or self.volume < 0:
            return False

        if self.open_time < 0 or self.close_time <= self.open_time:
            return False

        return (
            self.high >= max(self.open, self.close)
            and self.low <= min(self.open, self.close)
        )

    def __repr__(self) -> str:
        return (
            f"Candle(open_time={self.open_time}, "
            f"close_time={self.close_time}, "
            f"open={self.open}, high={self.high}, "
            f"low={self.low}, close={self.close}, "
            f"volume={self.volume})"
        )


def canonical_candle(raw: Dict[str, Any]) -> Optional[Candle]:
    """Convert one raw exchange candle into the canonical representation.

    Structural validation is performed here. Temporal confirmation is
    deliberately handled by confirm_candle(), where trusted exchange time
    is available.
    """
    if not isinstance(raw, dict):
        return None

    open_time_raw = raw.get("open_time", raw.get("timestamp"))
    close_time_raw = raw.get("close_time", raw.get("bar_end"))

    open_time = _epoch_seconds(open_time_raw)
    close_time = _epoch_seconds(close_time_raw)

    open_price = _number(raw.get("open"))
    high = _number(raw.get("high"))
    low = _number(raw.get("low"))
    close = _number(raw.get("close"))
    volume = _number(raw.get("volume"))

    if (
        open_time is None
        or close_time is None
        or open_price is None
        or high is None
        or low is None
        or close is None
        or volume is None
    ):
        return None

    candle = Candle(
        open_time=open_time,
        close_time=close_time,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )

    if not candle.validate_ohlc():
        return None

    return candle


def validate_candle_list(
    candles: List[Dict[str, Any]],
) -> Tuple[List[Candle], List[Dict[str, Any]]]:
    """Validate a candle batch without age-based stale classification.

    Rejects:
    - malformed candles
    - invalid OHLC
    - duplicate timestamps
    - non-increasing timestamps

    Historical age alone is not a rejection reason.
    """
    good: List[Candle] = []
    bad: List[Dict[str, Any]] = []

    seen_timestamps: set[float] = set()
    previous_timestamp: Optional[float] = None

    for raw in candles:
        candle = canonical_candle(raw)

        if candle is None:
            bad.append(raw)
            continue

        timestamp = candle.open_time

        if timestamp in seen_timestamps:
            bad.append(raw)
            continue

        if previous_timestamp is not None and timestamp <= previous_timestamp:
            bad.append(raw)
            continue

        seen_timestamps.add(timestamp)
        previous_timestamp = timestamp
        good.append(candle)

    return good, bad


def confirm_candle(
    candle: Candle,
    trusted_exchange_time: float,
    confirmation_buffer_seconds: float = (
        DEFAULT_CONFIRMATION_BUFFER_SECONDS
    ),
) -> bool:
    """Confirm that a candle has fully closed using trusted exchange time.

    The candle is confirmed only when:

        close_time <= trusted_exchange_time - buffer

    A local wall clock is never substituted for trusted exchange time.
    """
    if not isinstance(candle, Candle):
        return False

    trusted_time = _number(trusted_exchange_time)
    buffer = _number(confirmation_buffer_seconds)

    if trusted_time is None or buffer is None:
        return False

    if buffer < 0:
        return False

    if not candle.validate_ohlc():
        return False

    return candle.close_time <= trusted_time - buffer


class CandleCache:
    """Thread-safe TTL cache for canonical candles.

    This is a performance cache only. It does not replace the SQLite
    candle store and does not decide whether a candle is tradeable.
    """

    def __init__(self, ttl_seconds: float = 300.0) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be > 0")

        self._ttl: float = float(ttl_seconds)
        self._cache: Dict[str, Tuple[float, Candle]] = {}
        self._lock = threading.RLock()

    def get(self, key: str) -> Optional[Candle]:
        """Return an unexpired cached candle, otherwise None."""
        now = time.monotonic()

        with self._lock:
            entry = self._cache.get(key)

            if entry is None:
                return None

            stored_at, candle = entry

            if now - stored_at < self._ttl:
                return candle

            self._cache.pop(key, None)
            return None

    def set(self, key: str, candle: Candle) -> None:
        """Store one candle using a monotonic TTL clock."""
        if not isinstance(candle, Candle):
            raise TypeError("candle must be a Candle instance")

        with self._lock:
            self._cache[key] = (time.monotonic(), candle)

    def purge_stale(self) -> None:
        """Remove expired cache entries."""
        now = time.monotonic()

        with self._lock:
            stale_keys = [
                key
                for key, (stored_at, _candle) in self._cache.items()
                if now - stored_at >= self._ttl
            ]

            for key in stale_keys:
                self._cache.pop(key, None)

    def clear(self) -> None:
        """Clear all cached candles."""
        with self._lock:
            self._cache.clear()

    def __len__(self) -> int:
        """Return the number of currently stored cache entries."""
        with self._lock:
            return len(self._cache)
