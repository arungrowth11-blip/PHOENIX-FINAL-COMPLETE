from __future__ import annotations

from typing import Any, Dict, List

from exchange import ExchangeName
from exchange.adapter import BaseAdapter
from exchange.rate_limiter import RateLimiter
from exchange.timestamp import (
    server_time_epoch,
    timestamp_to_epoch,
    validate_timestamp_iso8601,
)


class DummyAdapter(BaseAdapter):
    async def get_tickers(self) -> Dict[str, Any]:
        raise NotImplementedError

    async def get_ohlcv(
        self,
        symbol: str,
        timeframe: str,
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    async def get_open_interest(
        self,
        symbol: str,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    async def get_server_time(self) -> float:
        raise NotImplementedError


def test_three_final_failures_trigger_cooldown() -> None:
    adapter = DummyAdapter(ExchangeName.BYBIT)

    assert adapter.consecutive_final_failures == 0
    assert adapter.cooldown_until == 0.0

    adapter.record_failure()
    assert adapter.consecutive_final_failures == 1
    assert adapter.cooldown_until == 0.0

    adapter.record_failure()
    assert adapter.consecutive_final_failures == 2
    assert adapter.cooldown_until == 0.0

    adapter.record_failure()
    assert adapter.consecutive_final_failures == 3
    assert adapter.cooldown_until > 0.0


def test_success_resets_only_own_exchange_state() -> None:
    bybit = DummyAdapter(ExchangeName.BYBIT)
    binance = DummyAdapter(ExchangeName.BINANCE)

    bybit.record_failure()
    assert bybit.consecutive_final_failures == 1

    binance.record_success()

    assert bybit.consecutive_final_failures == 1
    assert binance.consecutive_final_failures == 0

    bybit.record_success()
    assert bybit.consecutive_final_failures == 0
    assert bybit.cooldown_until == 0.0


def test_rate_limit_does_not_change_failure_counter() -> None:
    adapter = DummyAdapter(ExchangeName.BYBIT)
    limiter = RateLimiter(
        name=ExchangeName.BYBIT,
        capacity=1,
        refill_per_sec=0.0,
    )
    adapter.set_rate_limiter(limiter)

    assert adapter._check_rate_limit() is True
    assert adapter.consecutive_final_failures == 0

    assert adapter._check_rate_limit() is False
    assert adapter.consecutive_final_failures == 0


def test_rate_limiters_are_independent() -> None:
    bybit = RateLimiter(
        name=ExchangeName.BYBIT,
        capacity=1,
        refill_per_sec=0.0,
    )
    binance = RateLimiter(
        name=ExchangeName.BINANCE,
        capacity=1,
        refill_per_sec=0.0,
    )

    assert bybit.try_consume() is True
    assert bybit.try_consume() is False

    assert binance.try_consume() is True
    assert binance.try_consume() is False


def test_wait_for_token_times_out_without_refill() -> None:
    limiter = RateLimiter(
        name=ExchangeName.OKX,
        capacity=1,
        refill_per_sec=0.0,
    )

    assert limiter.try_consume() is True
    assert limiter.wait_for_token(timeout=0.01) is False


def test_server_time_milliseconds_are_normalized() -> None:
    seconds, fresh_seconds = server_time_epoch(1_700_000_000.0)
    milliseconds, fresh_milliseconds = server_time_epoch(1_700_000_000_000.0)

    assert seconds == 1_700_000_000.0
    assert milliseconds == 1_700_000_000.0
    assert fresh_seconds is False
    assert fresh_milliseconds is False


def test_missing_server_time_fails_closed() -> None:
    epoch, fresh = server_time_epoch(None)

    assert epoch is None
    assert fresh is False


def test_malformed_iso_timestamp_fails_closed() -> None:
    valid, epoch = validate_timestamp_iso8601("not-a-timestamp")

    assert valid is False
    assert epoch is None


def test_non_utc_iso_timestamp_fails_closed() -> None:
    valid, epoch = validate_timestamp_iso8601(
        "2026-01-01T00:00:00+05:30"
    )

    assert valid is False
    assert epoch is None


def test_old_timestamp_can_be_structurally_valid() -> None:
    epoch, fresh = timestamp_to_epoch(
        "2020-01-01T00:00:00Z",
        max_age_seconds=3600.0,
    )

    assert epoch is not None
    assert fresh is False
