from __future__ import annotations

import asyncio
import time
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market
from app.market_data.validation import validate_market


class BybitLinearPublic(PublicExchange):
    name = "BYBIT_LINEAR"

    def _check_payload(self, payload: Any) -> Any:
        if isinstance(payload, dict) and "retCode" in payload and int(payload.get("retCode", -1)) != 0:
            raise ExchangeError(f"BYBIT_LINEAR: retCode={payload.get('retCode')} {payload.get('retMsg')}")
        return payload

    async def server_time_ms(self) -> int:
        payload = await self._get("v5/market/time")
        result = payload.get("result", {})
        if result.get("timeNano"):
            value = int(result["timeNano"]) // 1_000_000
        elif result.get("timeSecond"):
            value = int(result["timeSecond"]) * 1000
        else:
            value = int(payload.get("time", 0))
        if value <= 0 or abs(value - int(time.time() * 1000)) > 180_000:
            raise ExchangeError("BYBIT_LINEAR: invalid server time / clock skew")
        return value

    async def _instruments(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor = None
        for _ in range(20):
            params = {"category": "linear", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            payload = await self._get("v5/market/instruments-info", params)
            result = payload.get("result", {})
            rows.extend(result.get("list", []))
            cursor = result.get("nextPageCursor") or None
            if not cursor:
                break
        else:
            raise ExchangeError("BYBIT_LINEAR: instrument pagination limit exceeded")
        return rows

    async def market_universe(self) -> list[Market]:
        instruments, tickers = await asyncio.gather(
            self._instruments(), self._get("v5/market/tickers", {"category": "linear"}))
        ticker_map = {x.get("symbol"): x for x in tickers.get("result", {}).get("list", [])}
        markets = []
        ticker_time = int(tickers.get("time") or 0) or None
        for item in instruments:
            symbol = str(item.get("symbol", "")); ticker = ticker_map.get(symbol)
            if not (item.get("status") == "Trading" and item.get("contractType") == "LinearPerpetual"
                    and item.get("quoteCoin") == "USDT" and item.get("settleCoin") == "USDT") or not ticker:
                continue
            try:
                market = Market(self.name, symbol, symbol, str(item["baseCoin"]), "USDT",
                                float(ticker["turnover24h"]), float(ticker["lastPrice"]),
                                float(ticker["bid1Price"]) if float(ticker.get("bid1Price", 0)) > 0 else None,
                                float(ticker["ask1Price"]) if float(ticker.get("ask1Price", 0)) > 0 else None,
                                ticker_time)
                markets.append(validate_market(market))
            except (KeyError, TypeError, ValueError):
                continue
        return markets

    async def candles(self, market: Market, timeframe: str, limit: int, now_ms: int) -> list[Candle]:
        mapping = {"4h": "240", "1h": "60", "30m": "30"}
        if timeframe not in mapping:
            raise ExchangeError(f"BYBIT_LINEAR: unsupported timeframe {timeframe}")
        payload = await self._get("v5/market/kline", {"category": "linear", "symbol": market.exchange_symbol,
                                                         "interval": mapping[timeframe], "limit": min(max(limit, 60), 1000)})
        raw = payload.get("result", {}).get("list", [])
        interval = self.supported_timeframes[timeframe]
        rows = []
        for item in raw:
            try:
                start = int(item[0]); close_time = start + interval - 1
                rows.append(Candle(start, close_time, float(item[1]), float(item[2]), float(item[3]),
                                   float(item[4]), float(item[5]), float(item[6]), close_time < now_ms))
            except (IndexError, TypeError, ValueError):
                raise ExchangeError(f"BYBIT_LINEAR: malformed {timeframe} candle")
        rows.sort(key=lambda x: x.open_time_ms)
        return self.validate_series([x for x in rows if x.close_time_ms < now_ms and x.confirmed], timeframe, now_ms)
