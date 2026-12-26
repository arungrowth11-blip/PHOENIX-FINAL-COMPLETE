from __future__ import annotations

import asyncio
import ipaddress
import logging
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.config import Settings, settings
from app.db import Database
from app.exchange.base import ExchangeError, PublicExchange
from app.exchange.registry import build_exchange
from app.paper.portfolio import PaperPortfolio, RiskRejected
from app.services.scanner import Scanner

BASE_DIR = Path(__file__).resolve().parent
LOGGER = logging.getLogger("nexus_quant")


def _is_loopback_bind(host: str) -> bool:
    if host.strip().lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip()).is_loopback
    except ValueError:
        return False


class PaperOpenRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30, pattern=r"^[A-Z0-9-]+$")


class AppServices:
    def __init__(self, config: Settings, database: Database,
                 exchange_factory: Callable[[str, Settings], PublicExchange]):
        self.settings = config
        self.database = database
        self.exchange_factory = exchange_factory
        self.scanner = Scanner(config, database, exchange_factory)
        self.paper = PaperPortfolio(database, config)
        self.background_task: asyncio.Task | None = None



def _exchange_key(exchange_name: str | None) -> str:
    value = (exchange_name or "").upper()
    if value.startswith("BINANCE"):
        return "BINANCE"
    if value.startswith("BYBIT"):
        return "BYBIT"
    if value.startswith("OKX"):
        return "OKX"
    raise HTTPException(status_code=400, detail="Unknown exchange in scan result")


async def _fresh_market(services: AppServices, exchange_name: str, symbol: str):
    key = _exchange_key(exchange_name)
    async with services.exchange_factory(key, services.settings) as exchange:
        server_now = await exchange.server_time_ms()
        markets = await exchange.market_universe()
        market = next((m for m in markets if m.symbol == symbol), None)
        if market is None:
            raise HTTPException(status_code=502, detail=f"{symbol} is not currently tradable on {key}")
        if market.observed_at_ms is None or not (-60_000 <= server_now - market.observed_at_ms <= services.settings.max_data_age_seconds * 1000):
            raise HTTPException(status_code=502, detail="Ticker is stale or has no exchange timestamp; paper operation rejected")
        if market.bid is None or market.ask is None or market.bid > market.ask:
            raise HTTPException(status_code=502, detail="Fresh, non-crossed bid/ask unavailable; paper fill rejected")
        return market


async def refresh_paper_marks(services: AppServices) -> dict:
    """Refresh all open paper positions with one public-universe fetch per exchange."""
    open_positions = services.paper.positions()
    grouped: dict[str, list[dict]] = {}
    for position in open_positions:
        grouped.setdefault(position["exchange_name"], []).append(position)

    results: list[dict] = []
    for exchange_name, positions in grouped.items():
        try:
            key = _exchange_key(exchange_name)
            async with services.exchange_factory(key, services.settings) as exchange:
                server_now = await exchange.server_time_ms()
                markets = await exchange.market_universe()
                market_map = {item.symbol: item for item in markets}
                for position in positions:
                    market = market_map.get(position["symbol"])
                    if market is None:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED",
                                        "error": "symbol missing from current exchange market universe"})
                        continue
                    if market.observed_at_ms is None or not (
                        -60_000 <= server_now - market.observed_at_ms <= services.settings.max_data_age_seconds * 1000
                    ):
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED",
                                        "error": "ticker timestamp missing or stale"})
                        continue
                    if market.bid is None or market.ask is None or market.bid > market.ask:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED",
                                        "error": "fresh non-crossed bid/ask unavailable"})
                        continue
                    try:
                        result = services.paper.mark_or_close(position["position_id"], market.last_price,
                                                              bid=market.bid, ask=market.ask)
                        results.append({"position_id": position["position_id"], "result": result["status"],
                                        "reason": result.get("reason")})
                    except RiskRejected as exc:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED",
                                        "error": str(exc)})
        except Exception as exc:
            LOGGER.warning("Paper mark refresh failed for %s: %s", exchange_name, exc)
            results.extend({"position_id": position["position_id"], "result": "MARK_FAILED",
                            "error": f"{type(exc).__name__}: {exc}"} for position in positions)

    updated = sum(1 for item in results if item["result"] != "MARK_FAILED")
    return {"updated": updated, "results": results, "account": services.paper.account()}


def create_app(config: Settings = settings, database: Database | None = None,
               exchange_factory: Callable[[str, Settings], PublicExchange] = build_exchange) -> FastAPI:
    if not _is_loopback_bind(config.host):
        raise RuntimeError(
            "Unauthenticated remote binding is disabled. Keep HOST on loopback until "
            "authentication, authorization, TLS and tenant isolation are implemented."
        )
    db = database or Database(config.database_path)
    services = AppServices(config, db, exchange_factory)

    async def periodic_scans() -> None:
        while True:
            await asyncio.sleep(config.scan_interval_seconds)
            try:
                await services.scanner.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Scheduled market scan failed; worker will retry next interval")

    async def periodic_paper_marks() -> None:
        while True:
            await asyncio.sleep(config.paper_mark_interval_seconds)
            if not services.paper.positions():
                continue
            try:
                await refresh_paper_marks(services)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Scheduled paper mark failed; stale marks are retained")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        tasks = [asyncio.create_task(periodic_paper_marks())]
        if config.auto_scan:
            tasks.append(asyncio.create_task(periodic_scans()))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass

    application = FastAPI(title=config.app_name, version="0.2.2", lifespan=lifespan)
    application.state.services = services
    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        return response

    application.mount("/static", StaticFiles(directory=BASE_DIR / "web" / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "web" / "templates")

    @application.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        return templates.TemplateResponse(request, "dashboard.html", {
            "app_name": config.app_name, "equity": config.paper_equity_usdt,
            "top_n": config.top_n_markets, "auto_scan": config.auto_scan,
            "risk_per_trade_pct": config.max_risk_per_trade_pct,
            "daily_loss_pct": config.max_daily_loss_pct,
            "max_drawdown_pct": config.max_drawdown_pct,
            "paper_mark_interval_seconds": config.paper_mark_interval_seconds,
            "position_size_pct": config.max_position_size_pct,
            "portfolio_risk_pct": config.max_portfolio_risk_pct,
            "paper_leverage": config.paper_max_leverage,
        })

    @application.get("/api/health")
    async def health():
        database_ok = db.healthcheck()
        if not database_ok:
            raise HTTPException(status_code=503, detail={"status": "degraded", "database": "unavailable"})
        return {"status": "ok", "app": config.app_name, "version": "0.2.2",
                "database": "ok", "scanner_running": services.scanner.running,
                "execution_mode": "PAPER_ONLY", "live_trading": False,
                "exchange_order_routes": False, "db_path_configured": True}

    @application.get("/api/state")
    async def state():
        return {"scanner_running": services.scanner.running, "latest_scan": db.latest_scan(),
                "recent_scans": db.recent_scans(), "paper_account": services.paper.account(),
                "paper_positions": services.paper.positions(), "settings": {
                    "universe_limit": config.top_n_markets,
                    "scan_interval_seconds": config.scan_interval_seconds,
                    "paper_reference_equity_usdt": config.paper_equity_usdt,
                    "exchange_priority": config.exchange_priority.split(","),
                    "auto_scan": config.auto_scan, "max_drawdown_pct": config.max_drawdown_pct, "paper_mark_interval_seconds": config.paper_mark_interval_seconds, "live_trading": False,
                    "order_routing": False}}

    @application.get("/api/paper/account")
    async def paper_account():
        return services.paper.account()

    @application.get("/api/paper/positions")
    async def paper_positions(include_closed: bool = False):
        return {"positions": services.paper.positions(include_closed=include_closed)}

    @application.post("/api/scan")
    async def start_scan():
        try:
            return await services.scanner.run_once()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/paper/positions/open")
    async def paper_open(body: PaperOpenRequest):
        latest = db.latest_scan()
        if not latest or latest.get("status") not in {"SCAN_COMPLETE", "PARTIAL_DATA"}:
            raise HTTPException(status_code=409, detail="No completed scan is available")
        signal = next((x for x in latest.get("decisions", [])
                       if x.get("symbol") == body.symbol and x.get("decision") == "CANDIDATE_ONLY"), None)
        if not signal or not signal.get("atr_abs_30m"):
            raise HTTPException(status_code=409, detail="Symbol is not a current CANDIDATE_ONLY signal")
        try:
            completed_at = datetime.fromisoformat(latest["completed_at"].replace("Z", "+00:00"))
            if completed_at.tzinfo is None:
                completed_at = completed_at.replace(tzinfo=timezone.utc)
            age_seconds = (datetime.now(timezone.utc) - completed_at.astimezone(timezone.utc)).total_seconds()
            if age_seconds < -60 or age_seconds > services.settings.max_data_age_seconds:
                raise HTTPException(status_code=409, detail="Candidate scan is stale; run a fresh scan before opening paper")
            market = await _fresh_market(services, signal.get("exchange"), body.symbol)
            signal_price = float(signal.get("last_price") or 0)
            if signal_price <= 0:
                raise HTTPException(status_code=409, detail="Candidate has no valid reference price")
            drift_pct = abs(market.last_price - signal_price) / signal_price * 100
            if drift_pct > services.settings.max_signal_price_drift_pct:
                raise HTTPException(status_code=409, detail=f"Market moved {drift_pct:.2f}% since signal; candidate invalidated")
            entry = market.ask if signal.get("side") == "LONG" else market.bid
            result = services.paper.open_from_signal(
                symbol=body.symbol, exchange=market.exchange, side=signal["side"],
                entry_price=float(entry), atr_abs=float(signal["atr_abs_30m"]))
            return result
        except RiskRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ExchangeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/paper/positions/{position_id}/close")
    async def paper_close(position_id: str):
        position = services.paper.get_position(position_id)
        if not position or position["status"] != "OPEN":
            raise HTTPException(status_code=404, detail="Open paper position not found")
        try:
            market = await _fresh_market(services, position["exchange_name"], position["symbol"])
            reference = market.bid if position["side"] == "LONG" else market.ask
            return services.paper.close_position(position_id, float(reference))
        except RiskRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ExchangeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/paper/mark")
    async def paper_mark():
        return await refresh_paper_marks(services)

    return application


app = create_app()
services = app.state.services


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)
