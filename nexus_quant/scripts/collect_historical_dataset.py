from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.backtest.archive import HistoricalDataset, create_archive
from app.config import settings
from app.exchange.registry import build_exchange
from app.derivatives.models import FundingEvent


TIMEFRAMES=("4h","1h","30m")


async def collect(exchange_name:str,symbol:str,days:int,output:Path)->Path:
    if not 90 <= days <= 180:
        raise ValueError("OOS collection requires between 90 and 180 calendar days")
    async with build_exchange(exchange_name,settings) as exchange:
        server_now=await exchange.server_time_ms()
        markets=await exchange.market_universe()
        market=next((row for row in markets if row.symbol==symbol),None)
        if market is None:
            raise RuntimeError(f"{symbol} is unavailable on {exchange.name}")
        if market.observed_at_ms is None:
            raise RuntimeError("Ticker timestamp is missing; refusing historical dataset capture")
        start_ms=((server_now-days*86_400_000)//14_400_000)*14_400_000
        end_ms=(server_now//1_800_000)*1_800_000
        instrument=await exchange.contract_spec(market)
        tiers=await exchange.maintenance_tiers(market,instrument)
        if not tiers:
            raise RuntimeError("No verified maintenance tiers returned")

        # All bar series are requested from the same instrument and same exchange.
        candles={}
        for timeframe in TIMEFRAMES:
            candles[timeframe]=tuple(await exchange.historical_candles(
                market,timeframe,start_ms=start_ms,end_ms=end_ms
            ))
        mark_candles=tuple(await exchange.historical_mark_candles(
            market,"30m",start_ms=start_ms,end_ms=end_ms
        ))

        if len(candles["30m"]) < days*48-4:
            raise RuntimeError("30m historical coverage is materially shorter than requested")
        if len(mark_candles) != len(candles["30m"]):
            raise RuntimeError("30m mark-price coverage differs from traded-price coverage")
        for timeframe in TIMEFRAMES:
            if not candles[timeframe]:
                raise RuntimeError(f"No {timeframe} historical candles returned")

        raw_funding=await exchange.funding_history(market,start_ms=start_ms,end_ms=end_ms)
        if not raw_funding:
            raise RuntimeError("No historical funding settlements returned")
        events=[]
        for index,event in enumerate(raw_funding):
            if event.mark_price is not None:
                exact_mark=event.mark_price
            else:
                if event.funding_time_ms % 60_000:
                    raise RuntimeError(f"Funding timestamp {event.funding_time_ms} is not aligned to a 1m mark candle")
                # Public mark-history APIs differ in page limits; rate-limit this exact-timestamp lookup.
                exact_mark=await exchange.mark_price_at(market,event.funding_time_ms)
                await asyncio.sleep(0.12)
            if exact_mark is None or exact_mark <= 0:
                raise RuntimeError("A funding settlement lacks its historical mark price")
            events.append(FundingEvent(
                event.exchange,event.exchange_symbol,event.funding_time_ms,
                event.funding_rate,exact_mark,
                event.source+"+EXACT_FUNDING_MINUTE_MARK",
            ))

        # Require every expected funding timestamp to have been preserved.
        times=[event.funding_time_ms for event in events]
        if times != sorted(set(times)):
            raise RuntimeError("Funding event history contains duplicates or non-monotonic timestamps")
        captured=datetime.now(timezone.utc).isoformat()
        dataset=HistoricalDataset(
            dataset_id=str(uuid.uuid4()),exchange=exchange.name,captured_at=captured,
            start_ms=start_ms,end_ms=end_ms,market=market,instrument=instrument,
            tiers=tuple(tiers),candles=candles,mark_candles=mark_candles,
            funding_events=tuple(events),source="LIVE_PUBLIC_EXCHANGE_DATA",
        )
        path=create_archive(dataset,output)
        return path


def main()->int:
    parser=argparse.ArgumentParser(description="Collect a checksum-verified live public market history archive.")
    parser.add_argument("--exchange",choices=("BINANCE","BYBIT","OKX"),default="OKX")
    parser.add_argument("--symbol",default="BTCUSDT")
    parser.add_argument("--days",type=int,default=90)
    parser.add_argument("--output",type=Path,default=Path("./data/historical"))
    args=parser.parse_args()
    try:
        stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        archive=args.output/f"{args.exchange.lower()}-{args.symbol.lower()}-{args.days}d-{stamp}.nqh.zip"
        result=asyncio.run(collect(args.exchange,args.symbol,args.days,archive))
        print(result)
        return 0
    except Exception as exc:
        print(f"HISTORICAL_DATA_COLLECTION_FAILED: {type(exc).__name__}: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
