from __future__ import annotations

from typing import Any, Dict, cast
from unittest.mock import AsyncMock, patch

from exchange.okx import OKX_BASE, OkxAdapter
from exchange.symbol import canonical_symbol


def test_okx_tickers_filter_usdt_swap_and_map_fields() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "code": "0",
        "msg": "",
        "data": [
            {
                "instType": "SWAP",
                "instId": "BTC-USDT-SWAP",
                "last": "100000",
                "askPx": "100001",
                "bidPx": "99999",
                "volCcy24h": "1234.5",
                "vol24h": "67890",
                "ts": "1740000000000",
            },
            {
                "instType": "SWAP",
                "instId": "BTC-USDC-SWAP",
                "last": "100000",
                "askPx": "100001",
                "bidPx": "99999",
                "volCcy24h": "1234.5",
                "vol24h": "67890",
                "ts": "1740000000000",
            },
        ],
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        result = cast(
            Dict[str, Any],
            __import__("asyncio").run(adapter.get_tickers()),
        )

    symbol = canonical_symbol("BTC-USDT-SWAP", adapter.name)

    assert list(result) == [symbol]
    assert result[symbol]["last_price"] == 100000.0
    assert result[symbol]["bid_price"] == 99999.0
    assert result[symbol]["ask_price"] == 100001.0
    assert result[symbol]["volume_24h"] == 67890.0
    assert result[symbol]["volume_currency_24h"] == 1234.5
    assert "quote_volume_usdt_24h" not in result[symbol]

    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/market/tickers",
        {"instType": "SWAP"},
    )


def test_okx_ohlcv_sorts_and_keeps_only_completed_candles() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "code": "0",
        "msg": "",
        "data": [
            [
                "1700003600000",
                "101",
                "102",
                "100",
                "101.5",
                "10",
                "10",
                "1015",
                "1",
            ],
            [
                "1700000000000",
                "100",
                "101",
                "99",
                "100.5",
                "12",
                "12",
                "1206",
                "1",
            ],
            [
                "1700007200000",
                "101.5",
                "103",
                "101",
                "102",
                "7",
                "7",
                "714",
                "0",
            ],
        ],
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        import asyncio

        candles = asyncio.run(
            adapter.get_ohlcv("BTC-USDT-SWAP", "1h")
        )

    assert len(candles) == 2
    assert candles[0]["open_time"] == 1700000000.0
    assert candles[1]["open_time"] == 1700003600.0

    assert candles[0]["close_time"] == 1700003600.0
    assert candles[1]["close_time"] == 1700007200.0

    assert candles[0]["close"] == 100.5
    assert candles[1]["close"] == 101.5
    assert candles[0]["volume"] == 12.0
    assert candles[0]["quote_volume_usdt"] == 1206.0

    assert candles[0]["confirmed"] is True
    assert candles[1]["confirmed"] is True

    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/market/candles",
        {
            "instId": "BTC-USDT-SWAP",
            "bar": "1H",
            "limit": 300,
        },
    )


def test_okx_open_interest_preserves_units_and_does_not_infer_usdt() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "code": "0",
        "msg": "",
        "data": [
            {
                "instId": "BTC-USDT-SWAP",
                "instType": "SWAP",
                "oi": "12345",
                "oiCcy": "123.45",
                "oiUsd": "7500000",
                "ts": "1740000000000",
            }
        ],
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        import asyncio

        result = asyncio.run(
            adapter.get_open_interest("BTC-USDT-SWAP")
        )

    assert result["open_interest_native"] == 12345.0
    assert result["open_interest_contracts"] == 12345.0
    assert result["open_interest_usd"] == 7500000.0
    assert result["open_interest_usdt"] is None
    assert result["open_interest_ccy"] == "123.45"
    assert result["exchange_timestamp"] == 1740000000.0

    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/public/open-interest",
        {
            "instType": "SWAP",
            "instId": "BTC-USDT-SWAP",
        },
    )


def test_okx_server_time_reads_data_array() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "code": "0",
        "msg": "",
        "data": [
            {
                "ts": "1740000000000",
            }
        ],
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        import asyncio

        result = asyncio.run(adapter.get_server_time())

    assert result == 1740000000.0

    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/public/time",
        {},
    )


def test_okx_instruments_keep_only_live_linear_usdt_swaps() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "code": "0",
        "msg": "",
        "data": [
            {
                "instType": "SWAP",
                "instId": "BTC-USDT-SWAP",
                "settleCcy": "USDT",
                "ctType": "linear",
                "state": "live",
                "tickSz": "0.1",
                "lotSz": "1",
                "minSz": "1",
                "ctVal": "0.001",
                "ctValCcy": "BTC",
                "lever": "100",
                "listTime": "1700000000000",
            },
            {
                "instType": "SWAP",
                "instId": "BTC-USDC-SWAP",
                "settleCcy": "USDC",
                "ctType": "linear",
                "state": "live",
            },
            {
                "instType": "SWAP",
                "instId": "ETH-USDT-SWAP",
                "settleCcy": "USDT",
                "ctType": "inverse",
                "state": "live",
            },
            {
                "instType": "SWAP",
                "instId": "XRP-USDT-SWAP",
                "settleCcy": "USDT",
                "ctType": "linear",
                "state": "suspend",
            },
        ],
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        import asyncio

        result = asyncio.run(adapter.get_instruments())

    assert len(result) == 1
    assert result[0]["exchange_symbol"] == "BTC-USDT-SWAP"
    assert result[0]["quote_asset"] == "USDT"
    assert result[0]["settle_currency"] == "USDT"
    assert result[0]["is_perpetual"] is True
    assert result[0]["is_linear"] is True
    assert result[0]["tick_size"] == 0.1
    assert result[0]["lot_size"] == 1.0
    assert result[0]["contract_value"] == 0.001
    assert result[0]["max_leverage"] == 100.0

    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/public/instruments",
        {"instType": "SWAP"},
    )


def test_okx_unsupported_timeframe_fails_closed_without_http_call() -> None:
    adapter = OkxAdapter()

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        import asyncio

        result = asyncio.run(
            adapter.get_ohlcv("BTC-USDT-SWAP", "2m")
        )

    assert result == []
    mocked_get.assert_not_awaited()


def test_okx_rate_limit_marker_does_not_count_as_exchange_failure() -> None:
    adapter = OkxAdapter()

    payload: Dict[str, Any] = {
        "_rate_limited": True,
    }

    with patch.object(
        adapter,
        "_get",
        new_callable=AsyncMock,
    ) as mocked_get:
        mocked_get.return_value = payload

        import asyncio

        result = asyncio.run(adapter.get_tickers())

    assert result == {}
    assert adapter.consecutive_final_failures == 0
    mocked_get.assert_awaited_once_with(
        f"{OKX_BASE}/market/tickers",
        {"instType": "SWAP"},
    )
