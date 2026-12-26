from __future__ import annotations

import asyncio
import time
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market
from app.market_data.validation import validate_market


class OKXSwapPublic(PublicExchange):
    name = "OKX_LINEAR_SWAP"

    def _check_payload(self, payload: Any) -> Any:
        if isinstance(payload, dict) and "code" in payload and str(payload.get("code")) != "0":
            raise ExchangeError(f"OKX_LINEAR_SWAP: code={payload.get('code')} {payload.get('msg')}")
        return payload

    async def server_time_ms(self) -> int:
        payload = await self._get("api/v5/public/time")
        rows = payload.get("data", [])
        value = int(rows[0]["ts"]) if rows and isinstance(rows[0], dict) else 0
        if value <= 0 or abs(value - int(time.time() * 1000)) > 180_000:
            raise ExchangeError("OKX_LINEAR_SWAP: invalid server time / clock skew")
        return value

    async def market_universe(self) -> list[Market]:
        instruments, tickers = await asyncio.gather(
            self._get("api/v5/public/instruments", {"instType": "SWAP"}),
            self._get("api/v5/market/tickers", {"instType": "SWAP"}))
        ticker_map = {x.get("instId"): x for x in tickers.get("data", [])}
        markets = []
        for item in instruments.get("data", []):
            inst_id = str(item.get("instId", "")); ticker = ticker_map.get(inst_id)
            if not (item.get("instType") == "SWAP" and item.get("ctType") == "linear"
                    and item.get("settleCcy") == "USDT" and item.get("state") == "live") or not ticker:
                continue
            try:
                base = str(item["uly"]).split("-")[0]
                last = float(ticker["last"])
                quote_volume = float(ticker.get("volCcyQuote24h") or 0)
                if quote_volume <= 0:
                    quote_volume = float(ticker.get("volCcy24h") or 0) * last
                market = Market(self.name, f"{base}USDT", inst_id, base, "USDT", quote_volume, last,
                                float(ticker["bidPx"]) if float(ticker.get("bidPx", 0) or 0) > 0 else None,
                                float(ticker["askPx"]) if float(ticker.get("askPx", 0) or 0) > 0 else None,
                                int(ticker.get("ts") or 0) or None)
                markets.append(validate_market(market))
            except (KeyError, TypeError, ValueError):
                continue
        return markets

    async def candles(self, market: Market, timeframe: str, limit: int, now_ms: int) -> list[Candle]:
        mapping = {"4h": "4H", "1h": "1H", "30m": "30m"}
        if timeframe not in mapping:
            raise ExchangeError(f"OKX_LINEAR_SWAP: unsupported timeframe {timeframe}")
        payload = await self._get("api/v5/market/candles", {"instId": market.exchange_symbol,
                                                               "bar": mapping[timeframe], "limit": min(max(limit, 60), 300)})
        interval = self.supported_timeframes[timeframe]
        rows = []
        for item in payload.get("data", []):
            try:
                start = int(item[0]); close_time = start + interval - 1
                confirmed = str(item[8]) == "1"
                rows.append(Candle(start, close_time, float(item[1]), float(item[2]), float(item[3]),
                                   float(item[4]), float(item[5]), float(item[7]), confirmed and close_time < now_ms))
            except (IndexError, TypeError, ValueError):
                raise ExchangeError(f"OKX_LINEAR_SWAP: malformed {timeframe} candle")
        rows.sort(key=lambda x: x.open_time_ms)
        return self.validate_series([x for x in rows if x.close_time_ms < now_ms and x.confirmed], timeframe, now_ms)
