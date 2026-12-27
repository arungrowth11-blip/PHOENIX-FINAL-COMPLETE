from dataclasses import replace
from datetime import datetime, timedelta, timezone
import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.derivatives.models import FundingSnapshot
from decimal import Decimal
from app.db import Database
from app.main import create_app, refresh_paper_marks
from tests.test_scanner_resilience import WorkingExchange
from tests.helpers import candidate_candles, market


def test_dashboard_api_end_to_end_read_only_and_paper_boundary(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "api.sqlite3", exchange_priority="BYBIT",
                     top_n_markets=1, candle_limit=60)
    app = create_app(config, Database(config.database_path), lambda *_: WorkingExchange())
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["live_trading"] is False

        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "Command Center" in dashboard.text

        state = client.get("/api/state")
        assert state.status_code == 200
        assert state.json()["paper_account"]["execution_mode"] == "PAPER_ONLY"

        scan = client.post("/api/scan")
        assert scan.status_code == 200
        assert scan.json()["status"] == "SCAN_COMPLETE"
        assert scan.json()["orders_submitted"] == 0

        account = client.get("/api/paper/account")
        assert account.status_code == 200
        assert account.json()["live_orders"] == 0
        assert client.get("/api/paper/positions").json()["positions"] == []


def test_no_live_order_or_trade_routes_exist(tmp_path):
    path = tmp_path / "routes.sqlite3"
    app = create_app(replace(Settings(), database_path=path), Database(path), lambda *_: WorkingExchange())
    paths = {route.path for route in app.routes}
    assert not any("/order" in path.lower() or "/trade" in path.lower() or "withdraw" in path.lower() for path in paths)


class CandidateExchange:
    name = "OKX_LINEAR_SWAP"

    def __init__(self, price_drift: float = 0.0):
        self.now = 1798252200000
        self.price_drift = price_drift

    async def __aenter__(self): return self
    async def __aexit__(self, *_): pass
    async def server_time_ms(self): return self.now
    async def funding_snapshot(self, market_obj):
        return FundingSnapshot(
            self.name, market_obj.exchange_symbol, Decimal("0.0001"),
            self.now, self.now + 8 * 60 * 60 * 1000,
            Decimal(str(market_obj.last_price)), self.now, "TEST_FIXTURE",
        )
    async def funding_history(self, market_obj, *, start_ms, end_ms): return []
    async def market_universe(self):
        close = candidate_candles("30m", 60, end_ms=self.now)[-1].close
        return [market("OKX_LINEAR_SWAP", observed_at_ms=self.now,
                       last_price=close * (1 + self.price_drift))]
    async def candles(self, market_obj, timeframe, limit, now):
        return candidate_candles(timeframe, 60, end_ms=now)


def test_api_paper_open_mark_close_end_to_end(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "paper-api.sqlite3",
                     exchange_priority="OKX", top_n_markets=1, candle_limit=60)
    app = create_app(config, Database(config.database_path), lambda *_: CandidateExchange())
    with TestClient(app) as client:
        scan = client.post("/api/scan")
        assert scan.status_code == 200
        payload = scan.json()
        assert payload["status"] == "SCAN_COMPLETE"
        assert payload["candidates"] == 1
        assert payload["decisions"][0]["decision"] == "CANDIDATE_ONLY"

        opened = client.post("/api/paper/positions/open", json={"symbol": "BTCUSDT"})
        assert opened.status_code == 200, opened.text
        position = opened.json()["position"]
        assert position["status"] == "OPEN"
        assert position["quantity"] > 0
        assert opened.json()["account"]["live_orders"] == 0

        marked = client.post("/api/paper/mark")
        assert marked.status_code == 200
        assert marked.json()["updated"] == 1

        closed = client.post(f"/api/paper/positions/{position['position_id']}/close")
        assert closed.status_code == 200, closed.text
        assert closed.json()["status"] == "CLOSED"
        assert closed.json()["position"]["status"] == "CLOSED"
        assert closed.json()["account"]["live_orders"] == 0


def test_api_rejects_candidate_after_excessive_market_drift(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "drift.sqlite3",
                     exchange_priority="OKX", top_n_markets=1, candle_limit=60)
    app = create_app(config, Database(config.database_path), lambda *_: CandidateExchange(0.02))
    with TestClient(app) as client:
        assert client.post("/api/scan").json()["candidates"] == 1
        opened = client.post("/api/paper/positions/open", json={"symbol": "BTCUSDT"})
        assert opened.status_code == 409
        assert "Market moved" in opened.json()["detail"]
        assert client.get("/api/paper/positions").json()["positions"] == []


def test_api_rejects_stale_candidate_scan(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "stale-scan.sqlite3",
                     exchange_priority="OKX", top_n_markets=1, candle_limit=60)
    app = create_app(config, Database(config.database_path), lambda *_: CandidateExchange())
    with TestClient(app) as client:
        assert client.post("/api/scan").json()["candidates"] == 1
        latest = app.state.services.database.latest_scan()
        latest["completed_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        app.state.services.database.save_scan(latest)
        opened = client.post("/api/paper/positions/open", json={"symbol": "BTCUSDT"})
        assert opened.status_code == 409
        assert "scan is stale" in opened.json()["detail"]


def test_remote_bind_is_refused_without_authentication(tmp_path):
    config = replace(Settings(), host="0.0.0.0", database_path=tmp_path / "remote.sqlite3")
    try:
        create_app(config, Database(config.database_path), lambda *_: WorkingExchange())
    except RuntimeError as exc:
        assert "Unauthenticated remote binding is disabled" in str(exc)
    else:
        raise AssertionError("remote bind should be refused until auth and tenant isolation exist")


def test_security_headers_are_added_to_http_responses(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "headers.sqlite3")
    app = create_app(config, Database(config.database_path), lambda *_: WorkingExchange())
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_health_endpoint_checks_database_availability(tmp_path):
    class BrokenHealthDatabase(Database):
        def healthcheck(self):
            return False

    config = replace(Settings(), database_path=tmp_path / "broken-health.sqlite3")
    app = create_app(config, BrokenHealthDatabase(config.database_path), lambda *_: WorkingExchange())
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["detail"]["database"] == "unavailable"


def test_health_endpoint_reports_v022_and_paper_only(tmp_path):
    config = replace(Settings(), database_path=tmp_path / "health-v022.sqlite3")
    app = create_app(config, Database(config.database_path), lambda *_: WorkingExchange())
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == "0.3.0"
    assert payload["execution_mode"] == "PAPER_ONLY"
    assert payload["live_trading"] is False
    assert payload["exchange_order_routes"] is False


async def test_grouped_paper_mark_refresh_triggers_stop_from_fresh_exchange_quote(tmp_path):
    from app.market_data.models import Market

    now = int(time.time() * 1000)
    config = replace(Settings(), database_path=tmp_path / "scheduled-mark.sqlite3")
    class StopQuoteExchange:
        name = "OKX_LINEAR_SWAP"
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def server_time_ms(self): return now
        async def funding_snapshot(self, market_obj):
            return FundingSnapshot(
                self.name, market_obj.exchange_symbol, Decimal("0.0001"),
                now, now + 8 * 60 * 60 * 1000,
                Decimal(str(market_obj.last_price)), now, "TEST_FIXTURE",
            )
        async def funding_history(self, market_obj, *, start_ms, end_ms): return []
        async def market_universe(self):
            stop = portfolio.positions()[0]["stop_price"]
            last = stop - 10.0
            return [Market(self.name, "BTCUSDT", "BTC-USDT-SWAP", "BTC", "USDT",
                           1_000_000_000.0, last, last - 1.0, last + 1.0, now)]
        async def candles(self, *args, **kwargs): return []

    app = create_app(config, Database(config.database_path), lambda *_: StopQuoteExchange())
    portfolio = app.state.services.paper
    opened = portfolio.open_from_signal(symbol="BTCUSDT", exchange="OKX_LINEAR_SWAP",
                                        side="LONG", entry_price=50000, atr_abs=100)
    result = await refresh_paper_marks(app.state.services)
    assert result["updated"] == 1
    assert result["results"][0]["result"] == "CLOSED"
    assert result["results"][0]["reason"] == "STOP_TRIGGERED"
    assert portfolio.get_position(opened["position"]["position_id"])["status"] == "CLOSED"
