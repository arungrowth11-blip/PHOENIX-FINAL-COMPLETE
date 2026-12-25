from __future__ import annotations

import time

from core.outcomes import Outcome
from exchange import ExchangeName
from exchange.candles import (
    Candle,
    CandleCache,
    canonical_candle,
    confirm_candle,
    validate_candle_list,
)
from exchange.failover import FailoverManager
from exchange.symbol import canonical_symbol, normalize_symbol


def make_candle(
    open_time: float = 1000.0,
    close_time: float = 1060.0,
) -> Candle:
    return Candle(
        open_time=open_time,
        close_time=close_time,
        open=100.0,
        high=110.0,
        low=90.0,
        close=105.0,
        volume=1000.0,
    )


def test_canonical_candle_accepts_valid_candle() -> None:
    candle = canonical_candle(
        {
            "open_time": 1000,
            "close_time": 1060,
            "open": 100,
            "high": 110,
            "low": 90,
            "close": 105,
            "volume": 1000,
        }
    )

    assert candle is not None
    assert candle.open_time == 1000.0
    assert candle.close_time == 1060.0


def test_canonical_candle_normalizes_milliseconds() -> None:
    candle = canonical_candle(
        {
            "open_time": 1_000_000_000_000,
            "close_time": 1_000_000_060_000,
            "open": 100,
            "high": 110,
            "low": 90,
            "close": 105,
            "volume": 1000,
        }
    )

    assert candle is not None
    assert candle.open_time == 1_000_000_000.0
    assert candle.close_time == 1_000_000_060.0


def test_historical_candle_is_not_rejected_for_age() -> None:
    candles, bad = validate_candle_list(
        [
            {
                "open_time": 1_577_836_800,
                "close_time": 1_577_836_860,
                "open": 100,
                "high": 110,
                "low": 90,
                "close": 105,
                "volume": 1000,
            }
        ]
    )

    assert len(candles) == 1
    assert bad == []


def test_duplicate_candle_is_rejected() -> None:
    rows = [
        {
            "open_time": 1000,
            "close_time": 1060,
            "open": 100,
            "high": 110,
            "low": 90,
            "close": 105,
            "volume": 1000,
        },
        {
            "open_time": 1000,
            "close_time": 1060,
            "open": 101,
            "high": 111,
            "low": 91,
            "close": 106,
            "volume": 1100,
        },
    ]

    good, bad = validate_candle_list(rows)

    assert len(good) == 1
    assert len(bad) == 1


def test_out_of_order_candle_is_rejected() -> None:
    rows = [
        {
            "open_time": 1060,
            "close_time": 1120,
            "open": 100,
            "high": 110,
            "low": 90,
            "close": 105,
            "volume": 1000,
        },
        {
            "open_time": 1000,
            "close_time": 1060,
            "open": 101,
            "high": 111,
            "low": 91,
            "close": 106,
            "volume": 1100,
        },
    ]

    good, bad = validate_candle_list(rows)

    assert len(good) == 1
    assert len(bad) == 1


def test_confirm_candle_respects_five_second_boundary() -> None:
    trusted_time = 1010.0

    assert confirm_candle(
        make_candle(close_time=1005.0),
        trusted_exchange_time=trusted_time,
    )

    assert not confirm_candle(
        make_candle(close_time=1005.0001),
        trusted_exchange_time=trusted_time,
    )


def test_confirm_candle_rejects_invalid_trusted_time() -> None:
    candle = make_candle()

    assert not confirm_candle(candle, trusted_exchange_time=float("nan"))


def test_candle_cache_basic_get_set() -> None:
    cache = CandleCache(ttl_seconds=10.0)
    candle = make_candle()

    assert cache.get("BTCUSDT:5m") is None

    cache.set("BTCUSDT:5m", candle)

    assert cache.get("BTCUSDT:5m") is candle
    assert len(cache) == 1


def test_candle_cache_expiry() -> None:
    cache = CandleCache(ttl_seconds=0.01)
    candle = make_candle()

    cache.set("BTCUSDT:5m", candle)

    time.sleep(0.03)

    assert cache.get("BTCUSDT:5m") is None


def test_symbol_normalization() -> None:
    assert (
        canonical_symbol("BTCUSDT", ExchangeName.BYBIT)
        == "BTC/USDT"
    )

    assert (
        canonical_symbol("BTCUSDT", ExchangeName.BINANCE)
        == "BTC/USDT"
    )

    assert (
        canonical_symbol("BTC-USDT-SWAP", ExchangeName.OKX)
        == "BTC/USDT"
    )


def test_symbol_reverse_normalization() -> None:
    canonical = "BTC/USDT"

    assert normalize_symbol(
        canonical,
        ExchangeName.BYBIT,
    ) == "BTCUSDT"

    assert normalize_symbol(
        canonical,
        ExchangeName.BINANCE,
    ) == "BTCUSDT"

    assert normalize_symbol(
        canonical,
        ExchangeName.OKX,
    ) == "BTC-USDT-SWAP"


def test_failover_priority() -> None:
    manager = FailoverManager()

    selection = manager.select_exchange()

    assert isinstance(selection, tuple)
    assert selection[0] is ExchangeName.BYBIT


def test_failover_moves_to_next_exchange() -> None:
    manager = FailoverManager()

    manager.adapters[ExchangeName.BYBIT].cooldown_until = (
        time.time() + 100.0
    )

    selection = manager.select_exchange()

    assert isinstance(selection, tuple)
    assert selection[0] is ExchangeName.BINANCE


def test_all_exchanges_unavailable_returns_data_unavailable() -> None:
    manager = FailoverManager()

    until = time.time() + 100.0

    for adapter in manager.adapters.values():
        adapter.cooldown_until = until

    selection = manager.select_exchange()

    assert selection is Outcome.DATA_UNAVAILABLE
    assert manager.should_degrade() is True
