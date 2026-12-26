import time

import pytest

from app.exchange.binance_futures import BinanceFuturesPublic
from app.exchange.bybit import BybitLinearPublic
from app.exchange.okx import OKXSwapPublic


def make_binance():
    adapter = BinanceFuturesPublic("https://example.invalid")
    async def get(path, params=None):
        if path.endswith("exchangeInfo"):
            return {"symbols": [{"symbol":"BTCUSDT","status":"TRADING","contractType":"PERPETUAL","quoteAsset":"USDT","marginAsset":"USDT","baseAsset":"BTC"}]}
        if path.endswith("ticker/24hr"):
            return [{"symbol":"BTCUSDT","quoteVolume":"1000000000","lastPrice":"50000","closeTime":1798243200000}]
        if path.endswith("ticker/bookTicker"):
            return [{"symbol":"BTCUSDT","bidPrice":"49999","askPrice":"50001","time":1798243200000}]
        if path.endswith("klines"):
            interval = 14_400_000 if params["interval"] == "4h" else 3_600_000 if params["interval"] == "1h" else 1_800_000
            now = 1798243200000
            return [[now-60*interval+i*interval,"50000","50100","49900","50050","10",now-60*interval+i*interval+interval-1,"500000","100","5","250000","0"] for i in range(60)]
        return {"serverTime": 1798243200000}
    adapter._get = get
    return adapter


def make_bybit():
    adapter = BybitLinearPublic("https://example.invalid")
    async def get(path, params=None):
        if path.endswith("instruments-info"):
            return {"result":{"list":[{"symbol":"BTCUSDT","contractType":"LinearPerpetual","status":"Trading","baseCoin":"BTC","quoteCoin":"USDT","settleCoin":"USDT"}],"nextPageCursor":""}}
        if path.endswith("tickers"):
            return {"time":1798243200000,"result":{"list":[{"symbol":"BTCUSDT","turnover24h":"1000000000","lastPrice":"50000","bid1Price":"49999","ask1Price":"50001"}]}}
        if path.endswith("kline"):
            interval = 14_400_000 if params["interval"] == "240" else 3_600_000 if params["interval"] == "60" else 1_800_000
            now = 1798243200000
            return {"result":{"list":[[str(now-60*interval+i*interval),"50000","50100","49900","50050","10","500000"] for i in reversed(range(60))]}}
        return {"retCode":0,"result":{"timeSecond":"1798243200"}}
    adapter._get = get
    return adapter


def make_okx():
    adapter = OKXSwapPublic("https://example.invalid")
    async def get(path, params=None):
        if path.endswith("instruments"):
            return {"code":"0","data":[{"instType":"SWAP","ctType":"linear","settleCcy":"USDT","state":"live","instId":"BTC-USDT-SWAP","uly":"BTC-USDT"}]}
        if path.endswith("tickers"):
            return {"code":"0","data":[{"instId":"BTC-USDT-SWAP","last":"50000","bidPx":"49999","askPx":"50001","volCcyQuote24h":"1000000000","ts":"1798243200000"}]}
        if path.endswith("candles"):
            interval = 14_400_000 if params["bar"] == "4H" else 3_600_000 if params["bar"] == "1H" else 1_800_000
            now = 1798243200000
            return {"code":"0","data":[[str(now-60*interval+i*interval),"50000","50100","49900","50050","10","10","500000","1"] for i in reversed(range(60))]}
        return {"code":"0","data":[{"ts":"1798243200000"}]}
    adapter._get = get
    return adapter


@pytest.mark.asyncio
@pytest.mark.parametrize("factory", [make_binance, make_bybit, make_okx])
async def test_exchange_adapter_normalizes_usdt_perpetual_and_closed_candles(factory, monkeypatch):
    adapter = factory()
    fixed_server_time = 1798243200000
    monkeypatch.setattr(time, "time", lambda: fixed_server_time / 1000)
    assert await adapter.server_time_ms() == fixed_server_time
    markets = await adapter.market_universe()
    assert len(markets) == 1
    assert markets[0].symbol == "BTCUSDT"
    assert markets[0].bid == 49999
    assert markets[0].ask == 50001
    assert markets[0].observed_at_ms == 1798243200000
    assert markets[0].last_price_exact == "50000"
    assert markets[0].bid_exact == "49999"
    assert markets[0].ask_exact == "50001"
    rows = await adapter.candles(markets[0], "4h", 60, fixed_server_time)
    assert len(rows) == 60
    assert rows[-1].close == 50050
    assert rows[-1].confirmed is True
