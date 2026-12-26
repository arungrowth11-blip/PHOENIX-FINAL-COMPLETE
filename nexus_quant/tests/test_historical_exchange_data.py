import time

import pytest

from app.exchange.okx import OKXSwapPublic
from app.market_data.models import Market
from app.market_data.validation import TIMEFRAME_MS


@pytest.mark.asyncio
async def test_okx_historical_candles_fetches_all_pages_without_silent_truncation(monkeypatch):
    interval = TIMEFRAME_MS["30m"]
    count = 350
    start_ms = 1_790_000_000_000
    end_ms = start_ms + count * interval
    monkeypatch.setattr(time, "time", lambda: (end_ms + interval) / 1000)
    market = Market(
        "OKX_LINEAR_SWAP", "BTCUSDT", "BTC-USDT-SWAP", "BTC", "USDT",
        1_000_000_000.0, 50_000.0, 49_999.0, 50_001.0, end_ms
    )
    rows = [
        [str(start_ms + i * interval), "50000", "50100", "49900", "50050",
         "10", "10", "500000", "1"]
        for i in range(count)
    ]
    calls = []

    async def fake_get(path, params=None):
        assert path == "api/v5/market/history-candles"
        calls.append(dict(params))
        cursor = int(params["after"])
        older = [row for row in rows if int(row[0]) < cursor]
        return {"code": "0", "data": list(reversed(older[-int(params["limit"]):]))}

    adapter = OKXSwapPublic("https://example.invalid")
    adapter._get = fake_get
    result = await adapter.historical_candles(
        market, "30m", start_ms=start_ms, end_ms=end_ms
    )
    assert len(result) == count
    assert len(calls) == 2
    assert calls[0]["limit"] == "300"
    assert result[0].open_time_ms == start_ms
    assert result[-1].open_time_ms == start_ms + (count - 1) * interval
    assert all(
        right.open_time_ms - left.open_time_ms == interval
        for left, right in zip(result, result[1:])
    )
