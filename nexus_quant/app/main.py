from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.config import Settings, settings
from app.db import Database
from app.exchange.base import ExchangeError, PublicExchange
from app.exchange.registry import build_exchange
from app.paper.portfolio import PaperPortfolio, RiskRejected
from app.services.scanner import Scanner
from app.security.identity import (
    AccountLocked, AuthenticationError, AuthorizationError, IdentityStore, Principal
)
from app.derivatives.models import FundingEvent
from app.ops.backup import backup_databases
from app.ops.metrics import metrics
from app.ops.logging_config import configure_logging

BASE_DIR = Path(__file__).resolve().parent
LOGGER = logging.getLogger("nexus_quant")
SESSION_COOKIE = "nexus_session"
CSRF_COOKIE = "nexus_csrf"
LOGIN_HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NEXUS QUANT Sign in</title><link rel="stylesheet" href="/static/style.css"><body><main class="main"><section class="panel" style="max-width:420px;margin:10vh auto"><div class="eyebrow">NEXUS QUANT / SECURE ACCESS</div><h1>Sign in</h1><p>Use your workspace credentials. Public registration is disabled.</p><form id="login-form"><label>Email</label><input name="email" type="email" autocomplete="username" required><label>Password</label><input name="password" type="password" autocomplete="current-password" required><button class="primary" type="submit">Sign in</button><p id="login-error" role="alert"></p></form></section></main><script src="/static/login.js" defer></script></body></html>"""


def _is_loopback_bind(host: str) -> bool:
    if host.strip().lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip()).is_loopback
    except ValueError:
        return False


class PaperOpenRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30, pattern=r"^[A-Z0-9-]+$")


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=256)


class CreateUserRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(pattern=r"^(viewer|operator|admin)$")


class ProvisionTenantRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    owner_email: str = Field(min_length=3, max_length=254)
    owner_password: str = Field(min_length=12, max_length=256)


class AppServices:
    def __init__(self, config: Settings, database: Database,
                 exchange_factory: Callable[[str, Settings], PublicExchange]):
        self.settings = config
        self.database = database
        self.exchange_factory = exchange_factory
        self.scanner = Scanner(config, database, exchange_factory)
        self.paper = PaperPortfolio(database, config)


class TenantServices:
    """Caches isolated AppServices; tenant identity is always server-derived."""
    def __init__(self, identity: IdentityStore, config: Settings,
                 exchange_factory: Callable[[str, Settings], PublicExchange]):
        self.identity, self.config, self.exchange_factory = identity, config, exchange_factory
        self._services: dict[str, AppServices] = {}

    def get(self, tenant_id: str) -> AppServices:
        if tenant_id not in self._services:
            db_path = self.identity.tenant_database_path(tenant_id)
            self._services[tenant_id] = AppServices(self.config, Database(db_path), self.exchange_factory)
        return self._services[tenant_id]

    def all(self) -> list[AppServices]:
        # One missing/corrupt tenant database must never terminate monitoring for
        # every other workspace. Do not silently initialise a missing tenant DB.
        available: list[AppServices] = []
        for tenant_id in self.identity.tenant_ids():
            try:
                path = self.identity.tenant_database_path(tenant_id)
                if not path.is_file():
                    LOGGER.error("Tenant database file is missing; tenant monitor skipped")
                    continue
                available.append(self.get(tenant_id))
            except Exception:
                LOGGER.exception("Tenant database could not be opened; other tenants continue")
        return available

    def healthcheck(self) -> dict[str, int | bool]:
        checked = 0
        unhealthy = 0
        for tenant_id in self.identity.tenant_ids():
            checked += 1
            try:
                path = self.identity.tenant_database_path(tenant_id)
                if not path.is_file():
                    unhealthy += 1
                    continue
                # Read-only, non-mutating health check; does not run schema migrations.
                uri = f"file:{path.as_posix()}?mode=ro"
                import sqlite3
                with sqlite3.connect(uri, uri=True, timeout=2) as conn:
                    result = conn.execute("PRAGMA quick_check").fetchone()
                    tables = {
                        row[0] for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                required = {
                    "scans", "paper_accounts", "paper_positions", "paper_ledger",
                    "paper_daily_snapshots", "paper_risk_state", "paper_funding_events",
                }
                if not result or result[0] != "ok" or not required.issubset(tables):
                    unhealthy += 1
            except Exception:
                unhealthy += 1
                LOGGER.exception("Tenant database health check failed")
        return {"checked": checked, "unhealthy": unhealthy, "healthy": unhealthy == 0}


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


async def _fresh_derivative_context(services: AppServices, exchange_name: str, symbol: str):
    key = _exchange_key(exchange_name)
    async with services.exchange_factory(key, services.settings) as exchange:
        server_now = await exchange.server_time_ms()
        markets = await exchange.market_universe()
        market = next((item for item in markets if item.symbol == symbol), None)
        if market is None:
            raise ExchangeError(f"{symbol} is no longer listed as a tradable market on {key}")
        if market.observed_at_ms is None or not (
            -60_000 <= server_now - market.observed_at_ms
            <= services.settings.max_data_age_seconds * 1000
        ):
            raise ExchangeError("Ticker is stale or lacks an exchange timestamp")
        if market.bid is None or market.ask is None or market.bid > market.ask:
            raise ExchangeError("Fresh, non-crossed bid/ask is required for paper entry")
        spec = await exchange.contract_spec(market)
        tiers = await exchange.maintenance_tiers(market, spec)
        if not tiers:
            raise ExchangeError("Verified maintenance tier schedule is required")
        if server_now - spec.source_timestamp_ms > 86_400_000:
            raise ExchangeError("Exchange contract specification is stale")
        if any(server_now - tier.source_timestamp_ms > 86_400_000 for tier in tiers):
            raise ExchangeError("Exchange maintenance tier data is stale")
        return market, spec, tiers, server_now


async def refresh_paper_marks(services: AppServices) -> dict:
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
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED", "error": "symbol missing from current exchange market universe"})
                        continue
                    if market.observed_at_ms is None or not (-60_000 <= server_now - market.observed_at_ms <= services.settings.max_data_age_seconds * 1000):
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED", "error": "ticker timestamp missing or stale"})
                        continue
                    if market.bid is None or market.ask is None or market.bid > market.ask:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED", "error": "fresh non-crossed bid/ask unavailable"})
                        continue
                    # Current mark price is a separate exchange field; liquidation and unrealised PnL
                    # must not use last trade or the executable bid/ask quote.
                    funding_snapshot = await exchange.funding_snapshot(market)
                    mark_age_ms = server_now - funding_snapshot.source_timestamp_ms
                    if mark_age_ms < -60_000 or mark_age_ms > services.settings.max_data_age_seconds * 1000:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED", "error": "exchange mark price is stale"})
                        continue
                    # Settle each exchange funding event only with the historical mark candle
                    # whose open timestamp equals the funding minute. Missing mark means pending.
                    try:
                        opened = datetime.fromisoformat(position["opened_at"].replace("Z", "+00:00"))
                        opened_ms = int(opened.timestamp() * 1000)
                        last_funding_ms = int(position.get("funding_last_time_ms") or opened_ms)
                        events = await exchange.funding_history(
                            market, start_ms=last_funding_ms + 1, end_ms=server_now
                        )
                        for raw_event in sorted(events, key=lambda item: item.funding_time_ms):
                            mark_at_funding = await exchange.mark_price_at(market, raw_event.funding_time_ms)
                            event = FundingEvent(
                                raw_event.exchange, raw_event.exchange_symbol,
                                raw_event.funding_time_ms, raw_event.funding_rate,
                                mark_at_funding, raw_event.source + "+MARK_CANDLE_OPEN_AT_FUNDING_MINUTE"
                            )
                            services.paper.apply_funding_event(position["position_id"], event)
                    except Exception as exc:
                        # Do not synthesize a funding cashflow; retry from the last settled timestamp.
                        LOGGER.warning("Funding settlement remains pending for %s: %s", position["symbol"], exc)
                    try:
                        result = services.paper.mark_or_close(
                            position["position_id"], market.last_price, bid=market.bid, ask=market.ask,
                            market_price_exact=market.last_price_exact,
                            bid_exact=market.bid_exact, ask_exact=market.ask_exact,
                            mark_price_exact=str(funding_snapshot.mark_price),
                        )
                        results.append({"position_id": position["position_id"], "result": result["status"], "reason": result.get("reason")})
                    except RiskRejected as exc:
                        results.append({"position_id": position["position_id"], "result": "MARK_FAILED", "error": str(exc)})
        except Exception as exc:
            LOGGER.warning("Paper mark refresh failed for %s: %s", exchange_name, exc)
            results.extend({"position_id": p["position_id"], "result": "MARK_FAILED", "error": f"{type(exc).__name__}: {exc}"} for p in positions)
    updated = sum(1 for item in results if item["result"] != "MARK_FAILED")
    return {"updated": updated, "results": results, "account": services.paper.account()}


def create_app(config: Settings = settings, database: Database | None = None,
               exchange_factory: Callable[[str, Settings], PublicExchange] = build_exchange) -> FastAPI:
    configure_logging()
    loopback = _is_loopback_bind(config.host)
    if not loopback and not (config.auth_enabled and config.cookie_secure and config.trusted_proxy_tls):
        raise RuntimeError("Unauthenticated remote binding is disabled; remote bind requires AUTH_ENABLED, COOKIE_SECURE and TRUST_PROXY_TLS behind a TLS reverse proxy")
    if config.auth_enabled:
        if len(config.session_secret) < 32:
            raise RuntimeError("SESSION_SECRET must contain at least 32 characters when authentication is enabled")
        if not config.cookie_secure or not config.trusted_proxy_tls:
            raise RuntimeError("Production authentication requires secure cookies and a trusted TLS reverse proxy")
        if not config.require_verified_derivative_tiers:
            raise RuntimeError("Authenticated production mode requires verified exchange instrument filters and maintenance tiers")

    identity = IdentityStore(config.identity_database_path, config.tenant_data_dir,
                             session_ttl_hours=config.session_ttl_hours, pepper=config.session_secret) if config.auth_enabled else None
    # In multi-tenant mode there is deliberately no shared/default trading database.
    default_db = None if identity else (database or Database(config.database_path))
    default_services = None if identity else AppServices(config, default_db, exchange_factory)
    tenant_services = TenantServices(identity, config, exchange_factory) if identity else None

    def request_services(request: Request) -> AppServices:
        return getattr(request.state, "services", default_services)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async def paper_monitor():
            while True:
                await asyncio.sleep(config.paper_mark_interval_seconds)
                current = tenant_services.all() if tenant_services else [default_services]
                for item in current:
                    if item.paper.positions():
                        try:
                            await refresh_paper_marks(item)
                        except Exception:
                            LOGGER.exception("Scheduled paper monitor failed; stale marks retained")
                if identity:
                    identity.cleanup_expired_sessions()

        async def scan_worker():
            while True:
                await asyncio.sleep(config.scan_interval_seconds)
                if not config.auto_scan:
                    continue
                current = tenant_services.all() if tenant_services else [default_services]
                for item in current:
                    try:
                        await item.scanner.run_once()
                    except Exception:
                        LOGGER.exception("Scheduled scan failed; next interval will retry")

        tasks = [asyncio.create_task(paper_monitor()), asyncio.create_task(scan_worker())]
        if config.backup_enabled:
            async def backup_worker():
                while True:
                    try:
                        backup_databases(
                            system_database=config.identity_database_path if identity else config.database_path,
                            tenant_directory=config.tenant_data_dir if identity else config.database_path.parent / "__no_tenants__",
                            backup_directory=config.backup_dir,
                            retention_count=config.backup_retention_count,
                        )
                        LOGGER.info("NEXUS database snapshot completed")
                    except Exception:
                        LOGGER.exception("NEXUS backup failed; previous verified archives are retained")
                    await asyncio.sleep(config.backup_interval_seconds)
            tasks.append(asyncio.create_task(backup_worker()))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass

    application = FastAPI(title=config.app_name, version="0.3.0", lifespan=lifespan)
    application.state.services = default_services
    application.state.identity = identity
    application.state.tenant_services = tenant_services

    @application.middleware("http")
    async def auth_and_security(request: Request, call_next):
        started = metrics.begin()
        path = request.url.path
        request.state.services = default_services
        safe = request.method in {"GET", "HEAD", "OPTIONS"}
        response = None
        try:
            if identity and path not in {"/auth/login", "/api/health"} and not path.startswith("/static/"):
                token = request.cookies.get(SESSION_COOKIE)
                principal = identity.resolve_session(
                    token,
                    csrf_token=request.headers.get("x-csrf-token"),
                    require_csrf=not safe,
                )
                required_role = "viewer"
                if path == "/metrics" or path.startswith("/api/admin/"):
                    required_role = "admin"
                if path.startswith("/api/platform/"):
                    required_role = "owner"
                elif request.method not in {"GET", "HEAD", "OPTIONS"} and path.startswith(("/api/scan", "/api/paper/")):
                    required_role = "operator"
                if not principal.permits(required_role):
                    response = JSONResponse({"detail": "Insufficient role"}, status_code=403)
                else:
                    request.state.principal = principal
                    request.state.services = tenant_services.get(principal.tenant_id)
            if response is None:
                response = await call_next(request)
        except AuthenticationError:
            response = HTMLResponse(LOGIN_HTML, status_code=200) if path == "/" and safe else JSONResponse({"detail": "Authentication required"}, status_code=401)
        except AuthorizationError as exc:
            response = JSONResponse({"detail": str(exc)}, status_code=403)
        except Exception:
            metrics.finish(request.method, "unhandled", 500, started)
            LOGGER.exception("Unhandled request failure")
            raise

        route = request.scope.get("route")
        route_name = getattr(route, "path", None) or ("auth_denied" if response.status_code in {401, 403} else "unmatched")
        metrics.finish(request.method, route_name, response.status_code, started)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if config.auth_enabled and config.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        response.headers["X-Request-Duration-Ms"] = str(round((time.perf_counter() - started) * 1000, 2))
        return response

    application.mount("/static", StaticFiles(directory=BASE_DIR / "web" / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "web" / "templates")

    @application.post("/auth/login")
    async def login(body: LoginRequest, request: Request, response: Response):
        if not identity:
            raise HTTPException(status_code=404, detail="Authentication is disabled in local development mode")
        try:
            principal, session, csrf = identity.login(body.email, body.password,
                                                       remote_ip=request.client.host if request.client else None)
        except AccountLocked as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except (AuthenticationError, ValueError) as exc:
            raise HTTPException(status_code=401, detail="Invalid email or password") from exc
        response.set_cookie(SESSION_COOKIE, session, max_age=config.session_ttl_hours * 3600,
                            httponly=True, secure=config.cookie_secure, samesite="strict", path="/")
        response.set_cookie(CSRF_COOKIE, csrf, max_age=config.session_ttl_hours * 3600,
                            httponly=False, secure=config.cookie_secure, samesite="strict", path="/")
        return {"authenticated": True, "user": {"email": principal.email, "role": principal.role, "tenant_id": principal.tenant_id}}

    @application.post("/auth/logout")
    async def logout(request: Request, response: Response):
        if identity and request.cookies.get(SESSION_COOKIE):
            identity.revoke_session(request.cookies[SESSION_COOKIE])
        response.delete_cookie(SESSION_COOKIE, path="/", secure=config.cookie_secure, httponly=True, samesite="strict")
        response.delete_cookie(CSRF_COOKIE, path="/", secure=config.cookie_secure, httponly=False, samesite="strict")
        return {"authenticated": False}

    @application.get("/auth/me")
    async def auth_me(request: Request):
        principal = getattr(request.state, "principal", None)
        if not principal:
            raise HTTPException(status_code=401, detail="Authentication required")
        return {"authenticated": True, "user": {"email": principal.email, "role": principal.role, "tenant_id": principal.tenant_id}}

    @application.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        services = request_services(request)
        principal = getattr(request.state, "principal", None)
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
            "user_email": principal.email if principal else "Local operator",
        })

    @application.get("/metrics")
    async def metrics_endpoint():
        return Response(metrics.prometheus_text(), media_type="text/plain; version=0.0.4; charset=utf-8")

    @application.get("/api/health")
    async def health():
        system_ok = identity.healthcheck() if identity else default_db.healthcheck()
        tenants = tenant_services.healthcheck() if tenant_services else {"checked": 0, "unhealthy": 0, "healthy": True}
        if not system_ok or not tenants["healthy"]:
            raise HTTPException(status_code=503, detail={
                "status": "degraded",
                "database": "unavailable" if not system_ok or not tenants["healthy"] else "ok",
                "identity_database": "ok" if system_ok and identity else ("disabled" if not identity else "unavailable"),
                "tenant_databases": tenants,
            })
        return {"status": "ok", "app": config.app_name, "version": "0.3.0",
                "identity_database": "ok" if identity else "disabled",
                "tenant_databases": tenants,
                "execution_mode": "PAPER_ONLY", "live_trading": False,
                "exchange_order_routes": False, "remote_access": bool(config.auth_enabled and config.cookie_secure and config.trusted_proxy_tls)}

    @application.get("/api/state")
    async def state(request: Request):
        services = request_services(request)
        db = services.database
        return {"scanner_running": services.scanner.running, "latest_scan": db.latest_scan(),
                "recent_scans": db.recent_scans(), "paper_account": services.paper.account(),
                "paper_positions": services.paper.positions(), "settings": {
                    "universe_limit": config.top_n_markets, "scan_interval_seconds": config.scan_interval_seconds,
                    "paper_reference_equity_usdt": config.paper_equity_usdt,
                    "exchange_priority": config.exchange_priority.split(","),
                    "auto_scan": config.auto_scan, "max_drawdown_pct": config.max_drawdown_pct,
                    "paper_mark_interval_seconds": config.paper_mark_interval_seconds,
                    "live_trading": False, "order_routing": False}}

    @application.get("/api/paper/account")
    async def paper_account(request: Request):
        return request_services(request).paper.account()

    @application.get("/api/paper/positions")
    async def paper_positions(request: Request, include_closed: bool = False):
        return {"positions": request_services(request).paper.positions(include_closed=include_closed)}

    @application.post("/api/scan")
    async def start_scan(request: Request):
        try:
            return await request_services(request).scanner.run_once()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/paper/positions/open")
    async def paper_open(body: PaperOpenRequest, request: Request):
        services = request_services(request)
        db = services.database
        latest = db.latest_scan()
        if not latest or latest.get("status") not in {"SCAN_COMPLETE", "PARTIAL_DATA"}:
            raise HTTPException(status_code=409, detail="No completed scan is available")
        signal = next((x for x in latest.get("decisions", []) if x.get("symbol") == body.symbol and x.get("decision") == "CANDIDATE_ONLY"), None)
        if not signal or not signal.get("atr_abs_30m"):
            raise HTTPException(status_code=409, detail="Symbol is not a current CANDIDATE_ONLY signal")
        try:
            completed_at = datetime.fromisoformat(latest["completed_at"].replace("Z", "+00:00"))
            if completed_at.tzinfo is None: completed_at = completed_at.replace(tzinfo=timezone.utc)
            age_seconds = (datetime.now(timezone.utc) - completed_at.astimezone(timezone.utc)).total_seconds()
            if age_seconds < -60 or age_seconds > services.settings.max_data_age_seconds:
                raise HTTPException(status_code=409, detail="Candidate scan is stale; run a fresh scan before opening paper")
            if services.settings.require_verified_derivative_tiers:
                market, instrument_spec, maintenance_tiers, server_now = await _fresh_derivative_context(
                    services, signal.get("exchange"), body.symbol
                )
            else:
                # Explicit local research mode only; authenticated production mode refuses this branch.
                market = await _fresh_market(services, signal.get("exchange"), body.symbol)
                instrument_spec, maintenance_tiers = None, None
                server_now = int(datetime.now(timezone.utc).timestamp() * 1000)
            signal_price = float(signal.get("last_price") or 0)
            if signal_price <= 0: raise HTTPException(status_code=409, detail="Candidate has no valid reference price")
            drift_pct = abs(market.last_price - signal_price) / signal_price * 100
            if drift_pct > services.settings.max_signal_price_drift_pct:
                raise HTTPException(status_code=409, detail=f"Market moved {drift_pct:.2f}% since signal; candidate invalidated")
            if signal.get("side") == "LONG":
                entry, entry_exact = market.ask, market.ask_exact
            else:
                entry, entry_exact = market.bid, market.bid_exact
            return services.paper.open_from_signal(
                symbol=body.symbol, exchange=market.exchange, side=signal["side"],
                entry_price=float(entry), atr_abs=float(signal["atr_abs_30m"]),
                entry_price_exact=entry_exact,
                instrument_spec=instrument_spec, maintenance_tiers=maintenance_tiers,
                funding_last_time_ms=server_now,
            )
        except RiskRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ExchangeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/paper/positions/{position_id}/close")
    async def paper_close(position_id: str, request: Request):
        services = request_services(request)
        position = services.paper.get_position(position_id)
        if not position or position["status"] != "OPEN":
            raise HTTPException(status_code=404, detail="Open paper position not found")
        try:
            market = await _fresh_market(services, position["exchange_name"], position["symbol"])
            reference = market.bid if position["side"] == "LONG" else market.ask
            reference_exact = market.bid_exact if position["side"] == "LONG" else market.ask_exact
            return services.paper.close_position(
                position_id, float(reference), exit_reference_exact=reference_exact
            )
        except RiskRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ExchangeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/paper/mark")
    async def paper_mark(request: Request):
        return await refresh_paper_marks(request_services(request))

    @application.post("/api/platform/tenants")
    async def provision_tenant(body: ProvisionTenantRequest, request: Request):
        if not identity: raise HTTPException(status_code=404, detail="Identity is disabled")
        try:
            owner = identity.provision_tenant(request.state.principal, body.name, body.owner_email, body.owner_password)
        except (ValueError, AuthorizationError) as exc:
            raise HTTPException(status_code=403 if isinstance(exc, AuthorizationError) else 400, detail=str(exc)) from exc
        # Materialize the new tenant's isolated database before returning the owner credentials.
        tenant_services.get(owner.tenant_id)
        return {"tenant": {"tenant_id": owner.tenant_id, "owner_email": owner.email, "role": owner.role}}

    @application.get("/api/admin/users")
    async def list_users(request: Request):
        if not identity: raise HTTPException(status_code=404, detail="Identity is disabled")
        return {"users": identity.list_users(request.state.principal)}

    @application.post("/api/admin/users")
    async def create_user(body: CreateUserRequest, request: Request):
        if not identity: raise HTTPException(status_code=404, detail="Identity is disabled")
        try:
            user = identity.create_user(request.state.principal, body.email, body.password, body.role)
        except (ValueError, AuthorizationError) as exc:
            raise HTTPException(status_code=403 if isinstance(exc, AuthorizationError) else 400, detail=str(exc)) from exc
        return {"user": {"user_id": user.user_id, "tenant_id": user.tenant_id, "email": user.email, "role": user.role}}

    return application


app = create_app()
services = app.state.services


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False,
                proxy_headers=settings.trusted_proxy_tls, forwarded_allow_ips=settings.trusted_proxy_ips)
