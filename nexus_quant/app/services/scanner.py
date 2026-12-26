from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

from app.config import Settings
from app.db import Database
from app.engine.decision import evaluate_market
from app.exchange.base import ExchangeError, PublicExchange
from app.exchange.registry import build_exchange
from app.exchange.resilience import ExchangeCircuitBreakers
from app.market_data.models import ExchangeHealth
from app.models import ScanReport


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Scanner:
    """Sequential exchange failover; one scan always uses one exchange data source."""

    def __init__(self, settings: Settings, database: Database,
                 exchange_factory: Callable[[str, Settings], PublicExchange] = build_exchange):
        self.settings = settings
        self.database = database
        self.exchange_factory = exchange_factory
        self._lock = asyncio.Lock()
        self.running = False
        self.circuit_breakers = ExchangeCircuitBreakers(threshold=3, cooldown_seconds=300.0)

    async def run_once(self) -> dict:
        if self._lock.locked():
            raise RuntimeError("A scan is already running")
        async with self._lock:
            self.running = True
            started_perf = time.perf_counter()
            started = utc_now()
            scan_id = str(uuid.uuid4())
            health: list[ExchangeHealth] = []
            errors: list[str] = []
            decisions = []
            exchange_used = None
            requested = scanned = 0
            status = "DATA_UNAVAILABLE"
            priorities = [x.strip().upper() for x in self.settings.exchange_priority.split(",") if x.strip()]
            try:
                for exchange_name in priorities:
                    can_attempt, cooldown_remaining = self.circuit_breakers.can_attempt(exchange_name, time.monotonic())
                    if not can_attempt:
                        message = f"{exchange_name}: circuit open for {cooldown_remaining:.0f}s after repeated scan failures"
                        health.append(ExchangeHealth(exchange_name, False, None, None, message))
                        errors.append(message)
                        continue
                    try:
                        async with self.exchange_factory(exchange_name, self.settings) as exchange:
                            t0 = time.perf_counter()
                            server_now = await exchange.server_time_ms()
                            markets = await exchange.market_universe()
                            latency = (time.perf_counter() - t0) * 1000
                            if not markets:
                                raise ExchangeError("no valid USDT linear perpetual markets returned")
                            # Stable deterministic ordering when volume ties.
                            fresh_markets = [m for m in markets if m.observed_at_ms is not None
                                and -60_000 <= server_now - m.observed_at_ms <= self.settings.max_data_age_seconds * 1000]
                            if not fresh_markets:
                                raise ExchangeError("ticker data is missing timestamps or exceeds configured staleness limit")
                            fresh_markets.sort(key=lambda m: (-m.quote_volume_24h, m.symbol))
                            selected = fresh_markets[:self.settings.top_n_markets]
                            if not selected:
                                raise ExchangeError("market universe is empty after ranking")
                            requested = len(selected)
                            exchange_used = exchange.name
                            health.append(ExchangeHealth(exchange.name, True, server_now, latency, None))
                            semaphore = asyncio.Semaphore(self.settings.request_concurrency)

                            async def inspect(market):
                                async with semaphore:
                                    try:
                                        series = await asyncio.gather(*(
                                            exchange.candles(market, tf, self.settings.candle_limit, server_now)
                                            for tf in ("4h", "1h", "30m")
                                        ))
                                        return evaluate_market(market.symbol,
                                            dict(zip(("4h", "1h", "30m"), series)), exchange.name), None
                                    except (ExchangeError, ValueError, TypeError, KeyError, IndexError) as exc:
                                        return None, f"{market.symbol}: {type(exc).__name__}: {exc}"

                            results = await asyncio.gather(*(inspect(m) for m in selected))
                            for decision, error in results:
                                if decision is not None:
                                    decisions.append(decision)
                                    scanned += 1
                                if error:
                                    errors.append(error)
                            if scanned > 0:
                                self.circuit_breakers.record_success(exchange_name)
                                status = "SCAN_COMPLETE" if scanned == requested else "PARTIAL_DATA"
                                break
                            self.circuit_breakers.record_failure(exchange_name, time.monotonic())
                            errors.append(f"{exchange.name}: no symbols passed market-data validation; trying next exchange")
                    except (ExchangeError, OSError, asyncio.TimeoutError, ValueError) as exc:
                        self.circuit_breakers.record_failure(exchange_name, time.monotonic())
                        health.append(ExchangeHealth(exchange_name, False, None, None, str(exc)))
                        errors.append(f"{exchange_name}: {type(exc).__name__}: {exc}")
                        continue
                if scanned == 0:
                    status = "DATA_UNAVAILABLE"
                    exchange_used = None
            except Exception as exc:
                decisions.clear()
                scanned = 0
                status = "INTERNAL_ERROR"
                errors.append(f"Unexpected scanner failure: {type(exc).__name__}: {exc}")
            finally:
                self.running = False

            completed = utc_now()
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            candidates = sum(1 for item in decisions if item.decision == "CANDIDATE_ONLY")
            report = ScanReport(scan_id, status, started, completed, exchange_used,
                                requested, scanned, candidates, decisions, errors,
                                [x.to_dict() for x in health], duration_ms)
            data = report.to_dict()
            self.database.save_scan(data)
            return data
