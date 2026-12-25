# exchange/rate_limiter.py — Weighted per-exchange token bucket
# ---------------------------------------------------------------------------
# One independent bucket exists for each exchange.
#
# A request reserves its request weight BEFORE HTTP is sent.
# RATE_LIMITED never changes exchange failure counters.

from __future__ import annotations

import threading
import time
from typing import Dict, Optional

from exchange import ExchangeName


class RateLimiter:
    """Thread-safe weighted token-bucket limiter."""

    DEFAULT_CAPACITY: Dict[ExchangeName, int] = {
        ExchangeName.BYBIT: 10,
        ExchangeName.BINANCE: 50,
        ExchangeName.OKX: 10,
    }

    DEFAULT_REFILL: Dict[ExchangeName, float] = {
        ExchangeName.BYBIT: 1.0,
        ExchangeName.BINANCE: 5.0,
        ExchangeName.OKX: 1.0,
    }

    def __init__(
        self,
        name: ExchangeName,
        capacity: Optional[int] = None,
        refill_per_sec: Optional[float] = None,
    ) -> None:
        resolved_capacity = (
            self.DEFAULT_CAPACITY.get(name, 10)
            if capacity is None
            else capacity
        )
        resolved_refill = (
            self.DEFAULT_REFILL.get(name, 1.0)
            if refill_per_sec is None
            else refill_per_sec
        )

        if resolved_capacity <= 0:
            raise ValueError("capacity must be > 0")

        if resolved_refill < 0:
            raise ValueError("refill_per_sec must be >= 0")

        self.name: ExchangeName = name
        self._capacity: int = resolved_capacity
        self._refill_per_sec: float = float(resolved_refill)
        self._tokens: float = float(resolved_capacity)
        self._last_refill: float = time.monotonic()
        self._lock = threading.Lock()

    @staticmethod
    def _validate_weight(weight: int) -> None:
        if isinstance(weight, bool) or weight <= 0:
            raise ValueError("weight must be a positive integer")

    def _refill(self) -> None:
        """Refill tokens. Caller must hold _lock."""
        now = time.monotonic()
        elapsed = now - self._last_refill

        if elapsed <= 0:
            return

        self._tokens = min(
            float(self._capacity),
            self._tokens + elapsed * self._refill_per_sec,
        )
        self._last_refill = now

    def try_consume(self, weight: int = 1) -> bool:
        """Try to reserve request weight immediately."""
        self._validate_weight(weight)

        if weight > self._capacity:
            return False

        with self._lock:
            self._refill()

            if self._tokens >= float(weight):
                self._tokens -= float(weight)
                return True

            return False

    def wait_for_token(
        self,
        timeout: Optional[float] = None,
        weight: int = 1,
    ) -> bool:
        """Wait for enough capacity to reserve the requested weight."""
        self._validate_weight(weight)

        if weight > self._capacity:
            return False

        start = time.monotonic()

        while True:
            with self._lock:
                self._refill()

                if self._tokens >= float(weight):
                    self._tokens -= float(weight)
                    return True

            if timeout is not None:
                elapsed = time.monotonic() - start
                remaining = timeout - elapsed

                if remaining <= 0:
                    return False

                sleep_for = min(0.01, remaining)
            else:
                sleep_for = 0.01

            time.sleep(sleep_for)

    def reset(self) -> None:
        """Restore this bucket to full capacity."""
        with self._lock:
            self._tokens = float(self._capacity)
            self._last_refill = time.monotonic()


_rate_limiter_cache: Dict[ExchangeName, RateLimiter] = {}
_rate_limiter_cache_lock = threading.Lock()


def get_rate_limiter(name: ExchangeName) -> RateLimiter:
    """Get/create the independent limiter for one exchange."""
    with _rate_limiter_cache_lock:
        limiter = _rate_limiter_cache.get(name)

        if limiter is None:
            limiter = RateLimiter(name=name)
            _rate_limiter_cache[name] = limiter

        return limiter


def reset_rate_limiter(name: ExchangeName) -> None:
    """Reset only one exchange's bucket."""
    with _rate_limiter_cache_lock:
        limiter = _rate_limiter_cache.get(name)

    if limiter is not None:
        limiter.reset()
