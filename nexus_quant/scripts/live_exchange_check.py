from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.exchange.registry import build_exchange


async def verify(name: str) -> dict:
    started = time.perf_counter()
    try:
        async with build_exchange(name, settings) as exchange:
            server_time = await exchange.server_time_ms()
            markets = await exchange.market_universe()
            if not markets:
                raise RuntimeError("No supported USDT linear perpetual markets returned")
            markets.sort(key=lambda m: (-m.quote_volume_24h, m.symbol))
            btc = next((m for m in markets if m.symbol == "BTCUSDT"), markets[0])
            candle_counts = {}
            for tf in ("4h", "1h", "30m"):
                rows = await exchange.candles(btc, tf, settings.candle_limit, server_time)
                candle_counts[tf] = len(rows)
            return {"exchange": exchange.name, "available": True, "server_time_ms": server_time,
                    "server_clock_skew_ms": server_time - int(time.time() * 1000),
                    "markets": len(markets), "symbol": btc.symbol,
                    "quote_volume_24h": btc.quote_volume_24h, "last_price": btc.last_price,
                    "candle_counts": candle_counts, "latency_ms": round((time.perf_counter()-started)*1000, 2)}
    except Exception as exc:
        return {"exchange": name, "available": False,
                "error": f"{type(exc).__name__}: {exc}",
                "latency_ms": round((time.perf_counter()-started)*1000, 2)}


async def main() -> int:
    results = await asyncio.gather(*(verify(x) for x in ("BINANCE", "BYBIT", "OKX")))
    print(json.dumps({"check": "LIVE_PUBLIC_MARKET_DATA", "read_only": True,
                      "no_orders": True, "results": results}, indent=2))
    return 0 if all(x["available"] for x in results) else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
