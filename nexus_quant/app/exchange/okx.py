from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any

from app.exchange.base import ExchangeError, PublicExchange
from app.market_data.models import Candle, Market
from app.market_data.validation import validate_market
from app.derivatives.models import FundingEvent, FundingSnapshot, InstrumentSpec, MaintenanceTier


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
                bid_raw = str(ticker["bidPx"])
                ask_raw = str(ticker["askPx"])
                bid_value = float(bid_raw) if float(bid_raw) > 0 else None
                ask_value = float(ask_raw) if float(ask_raw) > 0 else None
                market = Market(
                    self.name, f"{base}USDT", inst_id, base, "USDT", quote_volume, last,
                    bid_value, ask_value, int(ticker.get("ts") or 0) or None,
                    str(ticker["last"]), bid_raw if bid_value is not None else None,
                    ask_raw if ask_value is not None else None,
                )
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


    async def historical_candles(self, market: Market, timeframe: str, *,
                                 start_ms: int, end_ms: int) -> list[Candle]:
        mapping = {"4h": "4H", "1h": "1H", "30m": "30m"}
        if timeframe not in mapping or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("OKX_LINEAR_SWAP: invalid historical candle range")
        interval = self.supported_timeframes[timeframe]
        cursor_after = end_ms + 1
        rows_by_open: dict[int, Candle] = {}
        for _ in range(1000):
            if cursor_after <= start_ms:
                break
            payload = await self._get("api/v5/market/history-candles", {
                "instId": market.exchange_symbol, "bar": mapping[timeframe],
                "after": str(cursor_after), "limit": "300",
            })
            raw = payload.get("data", [])
            if not raw:
                break
            opens = []
            for item in raw:
                try:
                    open_ms = int(item[0])
                    close_ms = open_ms + interval - 1
                    opens.append(open_ms)
                    if (start_ms <= open_ms <= end_ms - interval
                            and close_ms < int(time.time() * 1000) and str(item[8]) == "1"):
                        rows_by_open[open_ms] = Candle(
                            open_ms, close_ms, float(item[1]), float(item[2]),
                            float(item[3]), float(item[4]), float(item[5]),
                            float(item[7]), True,
                        )
                except (IndexError, TypeError, ValueError) as exc:
                    raise ExchangeError(f"OKX_LINEAR_SWAP: malformed historical {timeframe} candle") from exc
            oldest = min(opens)
            next_after = oldest - 1
            if next_after >= cursor_after or len(raw) < 300:
                break
            cursor_after = next_after
        else:
            raise ExchangeError("OKX_LINEAR_SWAP: historical candle pagination limit exceeded")
        result = [rows_by_open[key] for key in sorted(rows_by_open)]
        if not result:
            raise ExchangeError("OKX_LINEAR_SWAP: historical range returned no confirmed candles")
        for previous, current in zip(result, result[1:]):
            if current.open_time_ms - previous.open_time_ms != interval:
                raise ExchangeError("OKX_LINEAR_SWAP: historical candles contain duplicate/gapped intervals")
        return result

    async def historical_mark_candles(self, market: Market, timeframe: str, *,
                                      start_ms: int, end_ms: int) -> list[Candle]:
        mapping = {"4h": "4H", "1h": "1H", "30m": "30m"}
        if timeframe not in mapping or start_ms <= 0 or end_ms <= start_ms:
            raise ExchangeError("OKX_LINEAR_SWAP: invalid historical mark candle range")
        interval = self.supported_timeframes[timeframe]
        cursor_after=end_ms+1
        by_open: dict[int,Candle]={}
        for _ in range(1000):
            if cursor_after <= start_ms:
                break
            payload=await self._get("api/v5/market/history-mark-price-candles",{
                "instId":market.exchange_symbol,"bar":mapping[timeframe],
                "after":str(cursor_after),"limit":"100"
            })
            raw=payload.get("data",[])
            if not raw:
                break
            opens=[]
            for item in raw:
                try:
                    open_ms=int(item[0]); close_ms=open_ms+interval-1; opens.append(open_ms)
                    if start_ms<=open_ms<=end_ms-interval and close_ms<int(time.time()*1000) and str(item[5])=="1":
                        by_open[open_ms]=Candle(open_ms,close_ms,float(item[1]),float(item[2]),
                            float(item[3]),float(item[4]),0.0,None,True)
                except (IndexError,TypeError,ValueError) as exc:
                    raise ExchangeError("OKX_LINEAR_SWAP: malformed historical mark candle") from exc
            oldest=min(opens); next_after=oldest-1
            if next_after>=cursor_after or len(raw)<100:
                break
            cursor_after=next_after
        else:
            raise ExchangeError("OKX_LINEAR_SWAP: mark-price pagination limit exceeded")
        result=[by_open[key] for key in sorted(by_open)]
        for left,right in zip(result,result[1:]):
            if right.open_time_ms-left.open_time_ms != interval:
                raise ExchangeError("OKX_LINEAR_SWAP: historical mark series contains a gap")
        if not result:
            raise ExchangeError("OKX_LINEAR_SWAP: historical mark range returned no candles")
        return result

    async def _instrument_row(self, market: Market) -> dict[str, Any]:
        payload = await self._get("api/v5/public/instruments", {"instType": "SWAP"})
        item = next((x for x in payload.get("data", []) if x.get("instId") == market.exchange_symbol), None)
        if not item:
            raise ExchangeError("OKX_LINEAR_SWAP: requested instrument specification not found")
        return item

    async def contract_spec(self, market: Market) -> InstrumentSpec:
        item = await self._instrument_row(market)
        if item.get("ctType") != "linear" or item.get("settleCcy") != "USDT" or item.get("state") != "live":
            raise ExchangeError("OKX_LINEAR_SWAP: instrument is not a live linear USDT swap")
        if item.get("ctValCcy") != market.base:
            raise ExchangeError("OKX_LINEAR_SWAP: contract value currency is not the canonical base currency")
        try:
            ct_val = Decimal(str(item["ctVal"]))
            lot = Decimal(str(item["lotSz"]))
            minimum = Decimal(str(item["minSz"]))
            tick = Decimal(str(item["tickSz"]))
            max_leverage = Decimal(str(item["lever"])) if item.get("lever") else None
            minimum_notional = Decimal("0")  # OKX specifies derivative minimum size in contracts (minSz).
            return InstrumentSpec(
                self.name, market.exchange_symbol, market.symbol, "linear", "USDT", ct_val,
                tick, lot, minimum, minimum_notional, None, max_leverage, None,
                int(time.time()*1000), "OKX_V5_PUBLIC_INSTRUMENTS"
            )
        except Exception as exc:
            raise ExchangeError(f"OKX_LINEAR_SWAP: incomplete linear contract specification: {exc}") from exc

    async def maintenance_tiers(self, market: Market, spec: InstrumentSpec) -> list[MaintenanceTier]:
        inst_family = "-".join(market.exchange_symbol.split("-")[:2])
        payload = await self._get("api/v5/public/position-tiers", {
            "tdMode": "isolated", "instType": "SWAP", "instFamily": inst_family
        })
        now = int(time.time()*1000)
        result = []
        for row in payload.get("data", []):
            maximum_contracts = Decimal(str(row["maxSz"]))
            maximum_notional = maximum_contracts * spec.base_units_per_contract * Decimal(str(market.last_price))
            result.append(MaintenanceTier(
                self.name, market.exchange_symbol, str(row["tier"]), maximum_notional,
                Decimal(str(row["mmr"])), Decimal("0"), Decimal(str(row["maxLever"])),
                now, "OKX_V5_PUBLIC_POSITION_TIERS", maximum_contracts
            ))
        if not result:
            raise ExchangeError("OKX_LINEAR_SWAP: no public isolated-margin position tiers returned")
        return result

    async def funding_snapshot(self, market: Market) -> FundingSnapshot:
        funding, mark = await asyncio.gather(
            self._get("api/v5/public/funding-rate", {"instId": market.exchange_symbol}),
            self._get("api/v5/public/mark-price", {"instType": "SWAP", "instId": market.exchange_symbol})
        )
        rates = funding.get("data", [])
        marks = mark.get("data", [])
        if not rates or not marks:
            raise ExchangeError("OKX_LINEAR_SWAP: current funding rate or mark price unavailable")
        rate, price = rates[0], marks[0]
        return FundingSnapshot(
            self.name, market.exchange_symbol, Decimal(str(rate["fundingRate"])),
            int(rate["fundingTime"]), int(rate["nextFundingTime"]) if rate.get("nextFundingTime") else None,
            Decimal(str(price["markPx"])), int(price["ts"]),
            "OKX_V5_PUBLIC_FUNDING_RATE_AND_MARK_PRICE"
        )


    async def mark_price_at(self, market: Market, timestamp_ms: int) -> Decimal:
        if timestamp_ms % 60_000:
            raise ExchangeError("OKX_LINEAR_SWAP: funding timestamp is not aligned to a one-minute mark candle")
        minute_open = timestamp_ms
        payload = await self._get("api/v5/market/history-mark-price-candles", {
            "instId": market.exchange_symbol, "bar": "1m",
            "after": str(minute_open + 1), "limit": "100"
        })
        rows = payload.get("data", [])
        row = next((x for x in rows if int(x[0]) == minute_open), None)
        if not row:
            raise ExchangeError("OKX_LINEAR_SWAP: no historical mark-price candle at funding minute")
        return Decimal(str(row[1]))

    async def funding_history(self, market: Market, *, start_ms: int, end_ms: int) -> list[FundingEvent]:
        if start_ms <= 0 or end_ms < start_ms:
            raise ExchangeError("OKX_LINEAR_SWAP: invalid funding history range")
        cursor_after = end_ms + 1
        events: dict[int, FundingEvent] = {}
        for _ in range(100):
            if cursor_after <= start_ms:
                break
            payload = await self._get("api/v5/public/funding-rate-history", {
                "instId": market.exchange_symbol, "after": str(cursor_after), "limit": "400"
            })
            raw = payload.get("data", [])
            if not raw:
                break
            times = []
            for row in raw:
                ts = int(row["fundingTime"])
                times.append(ts)
                if start_ms <= ts <= end_ms:
                    realized = row.get("realizedRate")
                    if realized in (None, ""):
                        raise ExchangeError("OKX_LINEAR_SWAP: historical funding event lacks actual realizedRate")
                    events[ts] = FundingEvent(
                        self.name, market.exchange_symbol, ts, Decimal(str(realized)), None,
                        "OKX_V5_PUBLIC_FUNDING_RATE_HISTORY_REALIZED_RATE_NO_MARK"
                    )
            oldest = min(times)
            next_after = oldest - 1
            if next_after >= cursor_after or len(raw) < 400:
                break
            cursor_after = next_after
        else:
            raise ExchangeError("OKX_LINEAR_SWAP: funding history pagination limit exceeded")
        return [events[key] for key in sorted(events)]

