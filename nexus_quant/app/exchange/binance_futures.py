from __future__ import annotations

import time
import asyncio
import aiohttp
import os
import hmac
import hashlib
from urllib.parse import urlencode
from decimal import Decimal
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market
from app.derivatives.models import FundingEvent, FundingSnapshot, InstrumentSpec, MaintenanceTier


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
                market = Market(
                    self.name, symbol, symbol, item["baseAsset"], "USDT",
                    float(ticker["quoteVolume"]), float(ticker["lastPrice"]),
                    bid if bid > 0 else None, ask if ask > 0 else None, observed,
                    str(ticker["lastPrice"]),
                    str(book["bidPrice"]) if bid > 0 else None,
                    str(book["askPrice"]) if ask > 0 else None,
                )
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


    async def historical_candles(self, market: Market, timeframe: str, *,
                                 start_ms: int, end_ms: int) -> list[Candle]:
        if timeframe not in {"4h", "1h", "30m"} or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("BINANCE_USDM: invalid historical candle range")
        interval = self.supported_timeframes[timeframe]
        cursor = start_ms - (start_ms % interval)
        rows_by_open: dict[int, Candle] = {}
        for _ in range(1000):
            if cursor > end_ms:
                break
            raw = await self._get("fapi/v1/klines", {
                "symbol": market.exchange_symbol, "interval": timeframe,
                "startTime": cursor, "endTime": end_ms, "limit": 1500,
            })
            if not raw:
                break
            for item in raw:
                try:
                    open_ms, close_ms = int(item[0]), int(item[6])
                    if close_ms >= end_ms or close_ms >= int(time.time() * 1000):
                        continue
                    rows_by_open[open_ms] = Candle(
                        open_ms, close_ms, float(item[1]), float(item[2]), float(item[3]),
                        float(item[4]), float(item[5]), float(item[7]), True
                    )
                except (IndexError, TypeError, ValueError) as exc:
                    raise ExchangeError(f"BINANCE_USDM: malformed historical {timeframe} candle") from exc
            last_open = max(int(item[0]) for item in raw)
            next_cursor = last_open + interval
            if next_cursor <= cursor or len(raw) < 1500:
                break
            cursor = next_cursor
        else:
            raise ExchangeError("BINANCE_USDM: historical candle pagination limit exceeded")
        result = [rows_by_open[key] for key in sorted(rows_by_open)
                  if start_ms <= rows_by_open[key].open_time_ms <= end_ms - interval]
        if not result:
            raise ExchangeError("BINANCE_USDM: historical range returned no confirmed candles")
        for previous, current in zip(result, result[1:]):
            if current.open_time_ms - previous.open_time_ms != interval:
                raise ExchangeError("BINANCE_USDM: historical candles contain duplicate/gapped intervals")
        return result

    async def historical_mark_candles(self, market: Market, timeframe: str, *,
                                      start_ms: int, end_ms: int) -> list[Candle]:
        if timeframe not in {"4h", "1h", "30m"} or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("BINANCE_USDM: invalid historical mark candle range")
        interval = self.supported_timeframes[timeframe]
        cursor = start_ms - (start_ms % interval)
        by_open: dict[int, Candle] = {}
        for _ in range(1000):
            if cursor > end_ms:
                break
            raw = await self._get("fapi/v1/markPriceKlines", {
                "symbol": market.exchange_symbol, "interval": timeframe,
                "startTime": cursor, "endTime": end_ms, "limit": 1500,
            })
            if not raw:
                break
            for item in raw:
                try:
                    open_ms, close_ms = int(item[0]), int(item[6])
                    if close_ms < end_ms and close_ms < int(time.time()*1000):
                        by_open[open_ms] = Candle(open_ms, close_ms, float(item[1]), float(item[2]),
                            float(item[3]), float(item[4]), 0.0, None, True)
                except (IndexError, TypeError, ValueError) as exc:
                    raise ExchangeError("BINANCE_USDM: malformed historical mark candle") from exc
            last = max(int(item[0]) for item in raw)
            next_cursor = last + interval
            if next_cursor <= cursor or len(raw) < 1500:
                break
            cursor = next_cursor
        else:
            raise ExchangeError("BINANCE_USDM: mark-price pagination limit exceeded")
        result = [by_open[key] for key in sorted(by_open) if start_ms <= key <= end_ms-interval]
        for left, right in zip(result, result[1:]):
            if right.open_time_ms-left.open_time_ms != interval:
                raise ExchangeError("BINANCE_USDM: historical mark series contains a gap")
        if not result:
            raise ExchangeError("BINANCE_USDM: historical mark range returned no candles")
        return result

    async def contract_spec(self, market: Market) -> InstrumentSpec:
        payload = await self._get("fapi/v1/exchangeInfo")
        item = next((x for x in payload.get("symbols", []) if x.get("symbol") == market.exchange_symbol), None)
        if not item or item.get("contractType") != "PERPETUAL" or item.get("marginAsset") != "USDT":
            raise ExchangeError("BINANCE_USDM: verified linear USDT perpetual instrument not found")
        filters = {x.get("filterType"): x for x in item.get("filters", [])}
        price_filter = filters.get("PRICE_FILTER", {})
        lot = filters.get("MARKET_LOT_SIZE") or filters.get("LOT_SIZE") or {}
        min_notional_filter = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL") or {}
        try:
            tick = Decimal(price_filter["tickSize"])
            step = Decimal(lot["stepSize"])
            minimum_quantity = Decimal(lot["minQty"])
            minimum_notional = Decimal(str(min_notional_filter.get("notional", min_notional_filter.get("minNotional", "0"))))
            maximum_quantity = Decimal(lot["maxQty"]) if lot.get("maxQty") else None
        except Exception as exc:
            raise ExchangeError(f"BINANCE_USDM: incomplete instrument filters: {exc}") from exc
        maximum_leverage = None
        return InstrumentSpec(self.name, market.exchange_symbol, market.symbol, "linear", "USDT",
                              Decimal("1"), tick, step, minimum_quantity, minimum_notional,
                              maximum_quantity, maximum_leverage, None, int(time.time()*1000),
                              "BINANCE_FAPI_EXCHANGE_INFO")

    async def maintenance_tiers(self, market: Market, spec: InstrumentSpec) -> list[MaintenanceTier]:
        api_key = os.getenv("BINANCE_API_KEY", "").strip()
        api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
        if not api_key or not api_secret:
            raise ExchangeError(
                "BINANCE_USDM: maintenance tiers require the signed USER_DATA leverage-bracket endpoint; "
                "configure a dedicated read-only key in the runtime secret store"
            )
        if not self.session:
            raise ExchangeError("BINANCE_USDM: adapter session is not open")
        params = {"symbol": market.exchange_symbol, "timestamp": int(time.time()*1000), "recvWindow": 5000}
        query = urlencode(params)
        signature = hmac.new(api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        url = self.base_url + "fapi/v1/leverageBracket"
        headers = {"X-MBX-APIKEY": api_key}
        try:
            async with self.semaphore:
                async with self.session.get(url, params={**params, "signature": signature}, headers=headers) as response:
                    if response.status != 200:
                        body = (await response.text())[:240]
                        raise ExchangeError(f"BINANCE_USDM: leverage-bracket HTTP {response.status}: {body}")
                    payload = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ExchangeError(f"BINANCE_USDM: leverage-bracket request failed: {exc}") from exc
        rows = payload if isinstance(payload, list) else [payload]
        item = next((x for x in rows if x.get("symbol") == market.exchange_symbol), None)
        if not item:
            raise ExchangeError("BINANCE_USDM: leverage-bracket response omitted requested symbol")
        now = int(time.time()*1000)
        result = []
        for row in item.get("brackets", []):
            result.append(MaintenanceTier(
                self.name, market.exchange_symbol, str(row["bracket"]),
                Decimal(str(row["notionalCap"])), Decimal(str(row["maintMarginRatio"])),
                Decimal(str(row.get("cum", "0"))), Decimal(str(row["initialLeverage"])),
                now, "BINANCE_SIGNED_USER_DATA_LEVERAGE_BRACKET"
            ))
        if not result:
            raise ExchangeError("BINANCE_USDM: empty leverage-bracket schedule")
        return result

    async def funding_snapshot(self, market: Market) -> FundingSnapshot:
        premium, history = await asyncio.gather(
            self._get("fapi/v1/premiumIndex", {"symbol": market.exchange_symbol}),
            self._get("fapi/v1/fundingRate", {"symbol": market.exchange_symbol, "limit": 1}),
        )
        if not history:
            raise ExchangeError("BINANCE_USDM: latest funding event unavailable")
        last = history[-1]
        now = int(premium.get("time") or int(time.time()*1000))
        return FundingSnapshot(
            self.name, market.exchange_symbol, Decimal(str(last["fundingRate"])),
            int(last["fundingTime"]), int(premium["nextFundingTime"]),
            Decimal(str(premium["markPrice"])), now, "BINANCE_FAPI_PREMIUM_INDEX_AND_FUNDING_HISTORY"
        )


    async def mark_price_at(self, market: Market, timestamp_ms: int) -> Decimal:
        if timestamp_ms % 60_000:
            raise ExchangeError("BINANCE_USDM: funding timestamp is not aligned to a one-minute mark candle")
        minute_open = timestamp_ms
        rows = await self._get("fapi/v1/markPriceKlines", {
            "symbol": market.exchange_symbol, "interval": "1m",
            "startTime": minute_open, "endTime": minute_open + 59_999, "limit": 1
        })
        row = next((x for x in rows if int(x[0]) == minute_open), None)
        if not row:
            raise ExchangeError("BINANCE_USDM: no mark-price candle at funding minute")
        return Decimal(str(row[1]))

    async def funding_history(self, market: Market, *, start_ms: int, end_ms: int) -> list[FundingEvent]:
        if start_ms <= 0 or end_ms < start_ms:
            raise ExchangeError("BINANCE_USDM: invalid funding history range")
        cursor = start_ms
        events: dict[int, FundingEvent] = {}
        for _ in range(100):
            if cursor > end_ms:
                break
            payload = await self._get("fapi/v1/fundingRate", {
                "symbol": market.exchange_symbol, "startTime": cursor,
                "endTime": end_ms, "limit": 1000
            })
            if not payload:
                break
            timestamps = []
            for row in payload:
                ts = int(row["fundingTime"])
                timestamps.append(ts)
                if start_ms <= ts <= end_ms:
                    mark = Decimal(str(row["markPrice"])) if row.get("markPrice") not in (None, "") else None
                    events[ts] = FundingEvent(
                        self.name, market.exchange_symbol, ts, Decimal(str(row["fundingRate"])),
                        mark, "BINANCE_FAPI_FUNDING_RATE_HISTORY_WITH_ASSOCIATED_MARK"
                    )
            next_cursor = max(timestamps) + 1
            if next_cursor <= cursor or len(payload) < 1000:
                break
            cursor = next_cursor
        else:
            raise ExchangeError("BINANCE_USDM: funding history pagination limit exceeded")
        return [events[key] for key in sorted(events)]
