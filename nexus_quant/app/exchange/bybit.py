from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market
from app.market_data.validation import validate_market
from app.derivatives.models import FundingEvent, FundingSnapshot, InstrumentSpec, MaintenanceTier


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
                bid_raw = str(ticker["bid1Price"])
                ask_raw = str(ticker["ask1Price"])
                bid_value = float(bid_raw) if float(bid_raw) > 0 else None
                ask_value = float(ask_raw) if float(ask_raw) > 0 else None
                market = Market(
                    self.name, symbol, symbol, str(item["baseCoin"]), "USDT",
                    float(ticker["turnover24h"]), float(ticker["lastPrice"]),
                    bid_value, ask_value, ticker_time, str(ticker["lastPrice"]),
                    bid_raw if bid_value is not None else None,
                    ask_raw if ask_value is not None else None,
                )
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


    async def historical_candles(self, market: Market, timeframe: str, *,
                                 start_ms: int, end_ms: int) -> list[Candle]:
        mapping = {"4h": "240", "1h": "60", "30m": "30"}
        if timeframe not in mapping or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("BYBIT_LINEAR: invalid historical candle range")
        interval = self.supported_timeframes[timeframe]
        cursor_end = end_ms
        rows_by_open: dict[int, Candle] = {}
        for _ in range(1000):
            if cursor_end < start_ms:
                break
            payload = await self._get("v5/market/kline", {
                "category": "linear", "symbol": market.exchange_symbol,
                "interval": mapping[timeframe], "start": start_ms,
                "end": cursor_end, "limit": 1000,
            })
            raw = payload.get("result", {}).get("list", [])
            if not raw:
                break
            opens = []
            for item in raw:
                try:
                    open_ms = int(item[0])
                    close_ms = open_ms + interval - 1
                    opens.append(open_ms)
                    if start_ms <= open_ms and close_ms < end_ms and close_ms < int(time.time() * 1000):
                        rows_by_open[open_ms] = Candle(
                            open_ms, close_ms, float(item[1]), float(item[2]),
                            float(item[3]), float(item[4]), float(item[5]),
                            float(item[6]), True,
                        )
                except (IndexError, TypeError, ValueError) as exc:
                    raise ExchangeError(f"BYBIT_LINEAR: malformed historical {timeframe} candle") from exc
            oldest = min(opens)
            next_end = oldest - 1
            if next_end >= cursor_end or len(raw) < 1000:
                break
            cursor_end = next_end
        else:
            raise ExchangeError("BYBIT_LINEAR: historical candle pagination limit exceeded")
        result = [rows_by_open[key] for key in sorted(rows_by_open)]
        if not result:
            raise ExchangeError("BYBIT_LINEAR: historical range returned no confirmed candles")
        for previous, current in zip(result, result[1:]):
            if current.open_time_ms - previous.open_time_ms != interval:
                raise ExchangeError("BYBIT_LINEAR: historical candles contain duplicate/gapped intervals")
        return result

    async def historical_mark_candles(self, market: Market, timeframe: str, *,
                                      start_ms: int, end_ms: int) -> list[Candle]:
        mapping = {"4h": "240", "1h": "60", "30m": "30"}
        if timeframe not in mapping or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("BYBIT_LINEAR: invalid historical mark candle range")
        interval = self.supported_timeframes[timeframe]
        cursor_end = end_ms
        by_open: dict[int, Candle] = {}
        for _ in range(1000):
            if cursor_end < start_ms:
                break
            payload = await self._get("v5/market/mark-price-kline", {
                "category": "linear", "symbol": market.exchange_symbol,
                "interval": mapping[timeframe], "start": start_ms,
                "end": cursor_end, "limit": 1000,
            })
            raw = payload.get("result", {}).get("list", [])
            if not raw:
                break
            opens=[]
            for item in raw:
                try:
                    open_ms=int(item[0]); close_ms=open_ms+interval-1; opens.append(open_ms)
                    if start_ms <= open_ms and close_ms < end_ms and close_ms < int(time.time()*1000):
                        by_open[open_ms]=Candle(open_ms,close_ms,float(item[1]),float(item[2]),
                            float(item[3]),float(item[4]),0.0,None,True)
                except (IndexError,TypeError,ValueError) as exc:
                    raise ExchangeError("BYBIT_LINEAR: malformed historical mark candle") from exc
            oldest=min(opens); next_end=oldest-1
            if next_end >= cursor_end or len(raw)<1000:
                break
            cursor_end=next_end
        else:
            raise ExchangeError("BYBIT_LINEAR: mark-price pagination limit exceeded")
        result=[by_open[key] for key in sorted(by_open)]
        for left,right in zip(result,result[1:]):
            if right.open_time_ms-left.open_time_ms != interval:
                raise ExchangeError("BYBIT_LINEAR: historical mark series contains a gap")
        if not result:
            raise ExchangeError("BYBIT_LINEAR: historical mark range returned no candles")
        return result

    async def _instrument_row(self, market: Market) -> dict[str, Any]:
        rows = await self._instruments()
        item = next((x for x in rows if x.get("symbol") == market.exchange_symbol), None)
        if not item:
            raise ExchangeError("BYBIT_LINEAR: requested instrument specification not found")
        return item

    async def contract_spec(self, market: Market) -> InstrumentSpec:
        item = await self._instrument_row(market)
        price_filter = item.get("priceFilter", {})
        lot_filter = item.get("lotSizeFilter", {})
        leverage_filter = item.get("leverageFilter", {})
        try:
            return InstrumentSpec(
                self.name, market.exchange_symbol, market.symbol, "linear", "USDT", Decimal("1"),
                Decimal(str(price_filter["tickSize"])),
                Decimal(str(lot_filter["qtyStep"])),
                Decimal(str(lot_filter["minOrderQty"])),
                Decimal(str(lot_filter.get("minNotionalValue", "0"))),
                Decimal(str(lot_filter["maxMktOrderQty"])) if lot_filter.get("maxMktOrderQty") else None,
                Decimal(str(leverage_filter["maxLeverage"])) if leverage_filter.get("maxLeverage") else None,
                int(item["fundingInterval"]) if item.get("fundingInterval") else None,
                int(time.time()*1000), "BYBIT_V5_INSTRUMENTS_INFO"
            )
        except Exception as exc:
            raise ExchangeError(f"BYBIT_LINEAR: incomplete instrument filters: {exc}") from exc

    async def maintenance_tiers(self, market: Market, spec: InstrumentSpec) -> list[MaintenanceTier]:
        rows: list[dict[str, Any]] = []
        cursor = None
        for _ in range(100):
            params = {"category": "linear", "symbol": market.exchange_symbol}
            if cursor:
                params["cursor"] = cursor
            payload = await self._get("v5/market/risk-limit", params)
            result = payload.get("result", {})
            rows.extend(result.get("list", []))
            cursor = result.get("nextPageCursor") or None
            if not cursor:
                break
        else:
            raise ExchangeError("BYBIT_LINEAR: risk tier pagination limit exceeded")
        now = int(time.time()*1000)
        result_tiers = []
        for row in rows:
            if row.get("symbol") != market.exchange_symbol:
                continue
            result_tiers.append(MaintenanceTier(
                self.name, market.exchange_symbol, str(row["id"]),
                Decimal(str(row["riskLimitValue"])),
                Decimal(str(row["maintenanceMargin"])),
                Decimal(str(row.get("mmDeduction", "0"))),
                Decimal(str(row["maxLeverage"])),
                now, "BYBIT_V5_PUBLIC_RISK_LIMIT"
            ))
        if not result_tiers:
            raise ExchangeError("BYBIT_LINEAR: public risk-limit response has no tiers for the instrument")
        return result_tiers

    async def funding_snapshot(self, market: Market) -> FundingSnapshot:
        ticker_payload = await self._get("v5/market/tickers", {
            "category": "linear", "symbol": market.exchange_symbol
        })
        rows = ticker_payload.get("result", {}).get("list", [])
        if not rows:
            raise ExchangeError("BYBIT_LINEAR: funding ticker is unavailable")
        ticker = rows[0]
        history = await self.funding_history(market, start_ms=1, end_ms=int(time.time()*1000))
        if not history:
            raise ExchangeError("BYBIT_LINEAR: latest settled funding event unavailable")
        latest = max(history, key=lambda event: event.funding_time_ms)
        return FundingSnapshot(
            self.name, market.exchange_symbol, Decimal(str(latest.funding_rate)),
            int(latest.funding_time_ms),
            int(ticker["nextFundingTime"]) if ticker.get("nextFundingTime") else None,
            Decimal(str(ticker["markPrice"])), int(ticker_payload.get("time") or time.time()*1000),
            "BYBIT_V5_TICKER_AND_FUNDING_HISTORY"
        )


    async def mark_price_at(self, market: Market, timestamp_ms: int) -> Decimal:
        if timestamp_ms % 60_000:
            raise ExchangeError("BYBIT_LINEAR: funding timestamp is not aligned to a one-minute mark candle")
        minute_open = timestamp_ms
        payload = await self._get("v5/market/mark-price-kline", {
            "category": "linear", "symbol": market.exchange_symbol, "interval": "1",
            "start": minute_open, "end": minute_open + 59_999
        })
        rows = payload.get("result", {}).get("list", [])
        row = next((x for x in rows if int(x[0]) == minute_open), None)
        if not row:
            raise ExchangeError("BYBIT_LINEAR: no mark-price candle at funding minute")
        return Decimal(str(row[1]))

    async def funding_history(self, market: Market, *, start_ms: int, end_ms: int) -> list[FundingEvent]:
        if start_ms <= 0 or end_ms < start_ms:
            raise ExchangeError("BYBIT_LINEAR: invalid funding history range")
        # Query bounded half-day windows. startTime/endTime are both supplied,
        # and each window stays comfortably below the 200-row endpoint maximum.
        cursor = start_ms
        events: dict[int, FundingEvent] = {}
        window_ms = 12 * 60 * 60 * 1000
        for _ in range(400):
            if cursor > end_ms:
                break
            window_end = min(end_ms, cursor + window_ms - 1)
            payload = await self._get("v5/market/funding/history", {
                "category": "linear", "symbol": market.exchange_symbol,
                "startTime": cursor, "endTime": window_end, "limit": 200
            })
            rows = payload.get("result", {}).get("list", [])
            for row in rows:
                ts = int(row["fundingRateTimestamp"])
                if cursor <= ts <= window_end:
                    events[ts] = FundingEvent(
                        self.name, market.exchange_symbol, ts,
                        Decimal(str(row["fundingRate"])), None,
                        "BYBIT_V5_FUNDING_HISTORY_NO_MARK"
                    )
            if len(rows) >= 200:
                raise ExchangeError("BYBIT_LINEAR: funding page hit maximum in 12h window; completeness is uncertain")
            cursor = window_end + 1
        else:
            raise ExchangeError("BYBIT_LINEAR: funding history window limit exceeded")
        return [events[key] for key in sorted(events)]
