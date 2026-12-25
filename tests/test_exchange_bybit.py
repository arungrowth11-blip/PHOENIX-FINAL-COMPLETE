from __future__ import annotations

from typing import Any, Dict

import pytest

from exchange import ExchangeName
from exchange.bybit import BybitAdapter
from exchange.retry import (
    MAX_INTERNAL_RETRIES,
    is_rate_limited,
    should_increment_counter,
    should_retry,
)


def test_retry_policy_internal_attempts() -> None:
    result: Dict[str, Any] = {"error": "timeout"}

    assert should_retry(result, 0) is True
    assert should_retry(result, 1) is True
    assert should_retry(result, 2) is True
    assert should_retry(result, MAX_INTERNAL_RETRIES) is False

    assert should_increment_counter(result, 0) is False
    assert should_increment_counter(result, 1) is False
    assert should_increment_counter(result, 2) is False
    assert should_increment_counter(result, MAX_INTERNAL_RETRIES) is True


def test_retry_policy_rate_limit_never_increments() -> None:
    result: Dict[str, Any] = {"_rate_limited": True}

    assert is_rate_limited(result) is True
    assert should_retry(result, 0) is False
    assert should_increment_counter(result, MAX_INTERNAL_RETRIES) is False


def test_bybit_name() -> None:
    adapter = BybitAdapter()

    assert adapter.name is ExchangeName.BYBIT


@pytest.mark.asyncio
async def test_bybit_ticker_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "retCode": 0,
            "retMsg": "OK",
            "time": 1_700_000_000_000,
            "result": {
                "category": "linear",
                "list": [
                    {
                        "symbol": "BTCUSDT",
                        "lastPrice": "100000",
                        "markPrice": "100001",
                        "indexPrice": "99999",
                        "bid1Price": "99999",
                        "ask1Price": "100001",
                        "bid1Size": "1.2",
                        "ask1Size": "1.3",
                        "turnover24h": "123456789",
                        "volume24h": "1234",
                        "openInterest": "50000",
                        "openInterestValue": "5000000000",
                        "singleOpenInterest": "25000",
                        "fundingRate": "0.0001",
                        "nextFundingTime": "1700003600000",
                    }
                ],
            },
        }

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_tickers()

    ticker = result["BTC/USDT"]

    assert ticker["quote_volume_usdt_24h"] == 123456789.0
    assert ticker["open_interest_usdt"] == 5000000000.0
    assert ticker["open_interest_native"] == 50000.0
    assert ticker["exchange_symbol"] == "BTCUSDT"


@pytest.mark.asyncio
async def test_bybit_open_interest_never_infers_usdt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "category": "linear",
                "list": [
                    {
                        "openInterest": "50000",
                        "singleOpenInterest": "25000",
                        "timestamp": "1700000000000",
                    }
                ],
            },
        }

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_open_interest("BTC/USDT")

    assert result["open_interest_native"] == 50000.0
    assert "open_interest_usdt" not in result


@pytest.mark.asyncio
async def test_bybit_kline_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        assert params["symbol"] == "BTCUSDT"
        assert params["interval"] == "5"

        return {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "symbol": "BTCUSDT",
                "category": "linear",
                "list": [
                    [
                        "1700000300000",
                        "101",
                        "103",
                        "100",
                        "102",
                        "20",
                        "2000",
                    ],
                    [
                        "1700000000000",
                        "100",
                        "102",
                        "99",
                        "101",
                        "10",
                        "1000",
                    ],
                ],
            },
        }

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_ohlcv(
        "BTC/USDT",
        "5m",
    )

    assert len(result) == 2
    assert result[0]["open_time"] == 1700000000.0
    assert result[0]["close_time"] == 1700000300.0
    assert result[1]["open_time"] == 1700000300.0
    assert result[1]["close_time"] == 1700000600.0


@pytest.mark.asyncio
async def test_bybit_server_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()

    async def fake_request(
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "timeSecond": "1700000000",
                "timeNano": "1700000000123456789",
            },
        }

    monkeypatch.setattr(
        adapter,
        "_request_with_retry",
        fake_request,
    )

    result = await adapter.get_server_time()

    assert result == 1700000000.0


@pytest.mark.asyncio
async def test_bybit_final_failure_increments_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()
    calls = 0

    async def fake_base_get(
        _self: Any,
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"error": "timeout"}

    monkeypatch.setattr(
        type(adapter).__mro__[1],
        "_get",
        fake_base_get,
    )

    result = await adapter._request_with_retry(
        "https://example.com",
        {},
    )

    assert "error" in result
    assert calls == MAX_INTERNAL_RETRIES + 1
    assert adapter.consecutive_final_failures == 1


@pytest.mark.asyncio
async def test_bybit_rate_limit_does_not_increment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = BybitAdapter()

    async def fake_base_get(
        _self: Any,
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {"_rate_limited": True}

    monkeypatch.setattr(
        type(adapter).__mro__[1],
        "_get",
        fake_base_get,
    )

    result = await adapter._request_with_retry(
        "https://example.com",
        {},
    )

    assert is_rate_limited(result)
    assert adapter.consecutive_final_failures == 0
