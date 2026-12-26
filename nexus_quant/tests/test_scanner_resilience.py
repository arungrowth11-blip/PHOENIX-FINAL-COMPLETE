from dataclasses import replace

import pytest

from app.config import Settings
from app.db import Database
from app.exchange.base import ExchangeError
from app.services.scanner import Scanner
from tests.helpers import candles, market


class BrokenExchange:
    name = "BROKEN"
    async def __aenter__(self): return self
    async def __aexit__(self, *_): pass
    async def server_time_ms(self): raise ExchangeError("simulated connection failure")


class WorkingExchange:
    name = "BYBIT_LINEAR"
    async def __aenter__(self): return self
    async def __aexit__(self, *_): pass
    async def server_time_ms(self): return 1798243200000
    async def market_universe(self): return [market()]
    async def candles(self, m, tf, limit, now): return candles(tf, 60, end_ms=now)


@pytest.mark.asyncio
async def test_scanner_fails_over_after_primary_exchange_failure(tmp_path):
    config = replace(Settings(), exchange_priority="BROKEN,BYBIT", top_n_markets=1, candle_limit=60)
    def factory(name, _):
        return BrokenExchange() if name == "BROKEN" else WorkingExchange()
    database = Database(tmp_path / "scanner.sqlite3")
    report = await Scanner(config, database, factory).run_once()
    assert report["status"] == "SCAN_COMPLETE"
    assert report["exchange"] == "BYBIT_LINEAR"
    assert report["symbols_requested"] == 1
    assert report["symbols_scanned"] == 1
    assert report["orders_submitted"] == 0
    assert report["exchange_health"][0]["available"] is False
    assert database.latest_scan()["scan_id"] == report["scan_id"]


@pytest.mark.asyncio
async def test_scanner_repeated_runs_are_independent_and_persisted(tmp_path):
    config = replace(Settings(), exchange_priority="BYBIT", top_n_markets=1, candle_limit=60)
    database = Database(tmp_path / "repeat.sqlite3")
    scanner = Scanner(config, database, lambda *_: WorkingExchange())
    first = await scanner.run_once()
    second = await scanner.run_once()
    assert first["scan_id"] != second["scan_id"]
    assert len(database.recent_scans(5)) == 2
    assert scanner.running is False


@pytest.mark.asyncio
async def test_scanner_recovers_after_transient_failure(tmp_path):
    config = replace(Settings(), exchange_priority="BYBIT", top_n_markets=1, candle_limit=60)
    database = Database(tmp_path / "recovery.sqlite3")
    attempts = {"count": 0}
    class RecoveringExchange(WorkingExchange):
        async def server_time_ms(self):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise ExchangeError("temporary upstream outage")
            return 1798243200000
    scanner = Scanner(config, database, lambda *_: RecoveringExchange())
    first = await scanner.run_once()
    second = await scanner.run_once()
    assert first["status"] == "DATA_UNAVAILABLE"
    assert second["status"] == "SCAN_COMPLETE"
    assert scanner.running is False
    assert len(database.recent_scans(5)) == 2


@pytest.mark.asyncio
async def test_scanner_fails_closed_when_all_exchanges_unavailable(tmp_path):
    config = replace(Settings(), exchange_priority="BROKEN1,BROKEN2", top_n_markets=1, candle_limit=60)
    database = Database(tmp_path / "all-down.sqlite3")
    scanner = Scanner(config, database, lambda *_: BrokenExchange())
    report = await scanner.run_once()
    assert report["status"] == "DATA_UNAVAILABLE"
    assert report["decisions"] == []
    assert report["orders_submitted"] == 0
    assert len(report["exchange_health"]) == 2
