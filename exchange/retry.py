# exchange/retry.py — Internal retry policy
# ---------------------------------------------------------------------------
# Internal retries never increment exchange failure counters.
# Only the final exhausted transport/API failure does.
#
# RATE_LIMITED and COOLDOWN are control states, not exchange failures.

from __future__ import annotations

from typing import Any


MAX_INTERNAL_RETRIES: int = 3

RATE_LIMITED_MARKER: str = "_rate_limited"
RATE_LIMITED_VALUE: bool = True

COOLDOWN_MARKER: str = "_cooldown"
COOLDOWN_VALUE: bool = True


def is_rate_limited(result: Any) -> bool:
    """Return True when the result represents local rate limiting."""
    if not isinstance(result, dict):
        return False

    return result.get(RATE_LIMITED_MARKER) is RATE_LIMITED_VALUE


def is_cooldown(result: Any) -> bool:
    """Return True when the exchange is already in cooldown."""
    if not isinstance(result, dict):
        return False

    return result.get(COOLDOWN_MARKER) is COOLDOWN_VALUE


def is_transport_failure(result: Any) -> bool:
    """Return True for transport/API failures suitable for retry."""
    if not isinstance(result, dict):
        return False

    if is_rate_limited(result) or is_cooldown(result):
        return False

    error = result.get("error")

    if error is None:
        return False

    return True


def should_retry(
    result: Any,
    attempt: int = 0,
) -> bool:
    """Return True only when another internal retry is allowed.

    With MAX_INTERNAL_RETRIES=3:
        attempt 0 -> retry
        attempt 1 -> retry
        attempt 2 -> retry
        attempt 3 -> final failure
    """
    if attempt < 0:
        return False

    if is_rate_limited(result) or is_cooldown(result):
        return False

    if attempt >= MAX_INTERNAL_RETRIES:
        return False

    return is_transport_failure(result)


def should_increment_counter(
    result: Any,
    attempt: int = 0,
) -> bool:
    """Return True only for the final exhausted failure."""
    if attempt < MAX_INTERNAL_RETRIES:
        return False

    if is_rate_limited(result) or is_cooldown(result):
        return False

    return is_transport_failure(result)
