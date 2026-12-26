from __future__ import annotations

import time
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market


class BinanceFuturesPublic(PublicExchange):
    name = "BINANCE_USDM"

    async def server_time_ms(self) -> int:
        payload = await self._get("fapi/v1/time")
        value = int(payload["serverTime"])
        if value <= 0 or abs(value - int(time.time() * 1000)) > 180_000:
            raise ExchangeError("BINANCE_USDM: invalid server time / clock skew")
        return value

    async def market_universe(self) -> list[Market]:
        import asyncio
        info, tickers, book_tickers = await asyncio.gather(
            self._get("fapi/v1/exchangeInfo"),
            self._get("fapi/v1/ticker/24hr"),
            self._get("fapi/v1/ticker/bookTicker"),
        )
        ticker_map = {x.get("symbol"): x for x in tickers if isinstance(x, dict)}
        book_map = {x.get("symbol"): x for x in book_tickers if isinstance(x, dict)}
        markets = []
        for item in info.get("symbols", []):
            symbol = str(item.get("symbol", ""))
            if not (item.get("status") == "TRADING" and item.get("contractType") == "PERPETUAL"
                    and item.get("quoteAsset") == "USDT" and item.get("marginAsset") == "USDT"):
                continue
            ticker = ticker_map.get(symbol)
            book = book_map.get(symbol, {})
            if not ticker:
                continue
            try:
                bid = float(book.get("bidPrice", 0) or 0)
                ask = float(book.get("askPrice", 0) or 0)
                observed = int(book.get("time") or ticker.get("closeTime") or 0) or None
                market = Market(self.name, symbol, symbol, item["baseAsset"], "USDT",
                                float(ticker["quoteVolume"]), float(ticker["lastPrice"]),
                                bid if bid > 0 else None, ask if ask > 0 else None, observed)
                from app.market_data.validation import validate_market
                markets.append(validate_market(market))
            except (KeyError, TypeError, ValueError):
                continue
        return markets

    async def candles(self, market: Market, timeframe: str, limit: int, now_ms: int) -> list[Candle]:
        if timeframe not in {"4h", "1h", "30m"}:
            raise ExchangeError(f"BINANCE_USDM: unsupported timeframe {timeframe}")
        raw = await self._get("fapi/v1/klines", {"symbol": market.exchange_symbol,
                                                   "interval": timeframe, "limit": min(max(limit, 60), 1500)})
        rows = []
        duration = self.supported_timeframes[timeframe]
        for item in raw:
            try:
                start = int(item[0]); close_time = int(item[6])
                rows.append(Candle(start, close_time, float(item[1]), float(item[2]), float(item[3]),
                                   float(item[4]), float(item[5]), float(item[7]), close_time < now_ms))
            except (IndexError, TypeError, ValueError):
                raise ExchangeError(f"BINANCE_USDM: malformed {timeframe} candle")
        rows.sort(key=lambda x: x.open_time_ms)
        return self.validate_series([x for x in rows if x.close_time_ms < now_ms and x.confirmed], timeframe, now_ms)
