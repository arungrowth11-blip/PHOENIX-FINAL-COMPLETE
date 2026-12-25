from __future__ import annotations

from typing import Any, Dict

import pytest

from exchange import ExchangeName
from exchange.binance import BinanceAdapter
from exchange.rate_limiter import RateLimiter


@pytest.mark.asyncio
async def test_binance_instrument_filtering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        assert request_weight == 1

        return {
            "symbols": [
                {
                    "symbol": "BTCUSDT",
                    "contractType": "PERPETUAL",
                    "status": "TRADING",
                    "baseAsset": "BTC",
                    "quoteAsset": "USDT",
                    "marginAsset": "USDT",
                },
                {
                    "symbol": "BTCUSD_PERP",
                    "contractType": "PERPETUAL",
                    "status": "TRADING",
                    "baseAsset": "BTC",
                    "quoteAsset": "USD",
                    "marginAsset": "BTC",
                },
                {
                    "symbol": "ETHUSDT",
                    "contractType": "CURRENT_QUARTER",
                    "status": "TRADING",
                    "baseAsset": "ETH",
                    "quoteAsset": "USDT",
                    "marginAsset": "USDT",
                },
            ]
        }

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_instruments()

    assert list(result) == ["BTC/USDT"]
    assert result["BTC/USDT"]["exchange_symbol"] == "BTCUSDT"


@pytest.mark.asyncio
async def test_binance_ticker_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        if url.endswith("/exchangeInfo"):
            return {
                "symbols": [
                    {
                        "symbol": "BTCUSDT",
                        "contractType": "PERPETUAL",
                        "status": "TRADING",
                        "baseAsset": "BTC",
                        "quoteAsset": "USDT",
                        "marginAsset": "USDT",
                    }
                ]
            }

        if url.endswith("/ticker/24hr"):
            assert request_weight == 40
            return [
                {
                    "symbol": "BTCUSDT",
                    "lastPrice": "100000",
                    "volume": "1234",
                    "quoteVolume": "123456789",
                    "closeTime": 1700000060000,
                }
            ]

        if url.endswith("/ticker/bookTicker"):
            assert request_weight == 5
            return [
                {
                    "symbol": "BTCUSDT",
                    "bidPrice": "99999",
                    "bidQty": "1.2",
                    "askPrice": "100001",
                    "askQty": "1.3",
                }
            ]

        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_tickers()

    ticker = result["BTC/USDT"]

    assert ticker["last_price"] == 100000.0
    assert ticker["quote_volume_usdt_24h"] == 123456789.0
    assert ticker["volume_24h"] == 1234.0
    assert ticker["bid_price"] == 99999.0
    assert ticker["ask_price"] == 100001.0
    assert ticker["open_interest_usdt"] is None


@pytest.mark.asyncio
async def test_binance_ohlcv_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        assert params["symbol"] == "BTCUSDT"
        assert params["interval"] == "5m"
        assert params["limit"] == 250

        return [
            [
                1700000300000,
                "101",
                "103",
                "100",
                "102",
                "20",
                1700000599999,
                "2040",
                10,
                "10",
                "1020",
                "0",
            ],
            [
                1700000000000,
                "100",
                "102",
                "99",
                "101",
                "10",
                1700000299999,
                "1010",
                10,
                "5",
                "505",
                "0",
            ],
        ]

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_ohlcv("BTC/USDT", "5m")

    assert len(result) == 2
    assert result[0]["open_time"] == 1700000000.0
    assert result[0]["close_time"] == 1700000300.0
    assert result[1]["open_time"] == 1700000300.0


@pytest.mark.asyncio
async def test_binance_oi_uses_authoritative_value_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        if url.endswith("/openInterest"):
            return {
                "symbol": "BTCUSDT",
                "openInterest": "50000",
                "time": 1700000000000,
            }

        if url.endswith("/openInterestHist"):
            return [
                {
                    "symbol": "BTCUSDT",
                    "sumOpenInterest": "50000",
                    "sumOpenInterestValue": "5000000000",
                    "timestamp": 1700000000000,
                }
            ]

        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_open_interest("BTC/USDT")

    assert result["open_interest_native"] == 50000.0
    assert result["open_interest_usdt"] == 5000000000.0


@pytest.mark.asyncio
async def test_binance_oi_does_not_copy_native_to_usdt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        if url.endswith("/openInterest"):
            return {
                "symbol": "BTCUSDT",
                "openInterest": "50000",
                "time": 1700000000000,
            }

        if url.endswith("/openInterestHist"):
            return []

        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_open_interest("BTC/USDT")

    assert result["open_interest_native"] == 50000.0
    assert result["open_interest_usdt"] is None


@pytest.mark.asyncio
async def test_binance_server_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BinanceAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        assert request_weight == 1

        return {"serverTime": 1700000000000}

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_server_time()

    assert result == 1700000000.0


def test_binance_weighted_limiter() -> None:
    limiter = RateLimiter(
        name=ExchangeName.BINANCE,
        capacity=50,
        refill_per_sec=0.0,
    )

    assert limiter.try_consume(40) is True
    assert limiter.try_consume(5) is True
    assert limiter.try_consume(5) is True
    assert limiter.try_consume(1) is False
