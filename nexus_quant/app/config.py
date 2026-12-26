from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


def _float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    if not (value == value and abs(value) != float("inf")):
        return default
    return max(minimum, min(value, maximum))


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "NEXUS QUANT")
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = _int("PORT", 8080, 1, 65535)
    database_path: Path = Path(os.getenv("DATABASE_PATH", "./data/nexus_quant.sqlite3"))
    binance_base_url: str = os.getenv("BINANCE_FUTURES_BASE_URL", "https://fapi.binance.com").rstrip("/")
    bybit_base_url: str = os.getenv("BYBIT_BASE_URL", "https://api.bybit.com").rstrip("/")
    okx_base_url: str = os.getenv("OKX_BASE_URL", "https://www.okx.com").rstrip("/")
    exchange_priority: str = os.getenv("EXCHANGE_PRIORITY", "BYBIT,OKX,BINANCE")
    top_n_markets: int = _int("TOP_N_MARKETS", 50, 1, 100)
    scan_interval_seconds: int = _int("SCAN_INTERVAL_SECONDS", 1800, 60, 86400)
    paper_mark_interval_seconds: int = _int("PAPER_MARK_INTERVAL_SECONDS", 30, 10, 300)
    request_concurrency: int = _int("REQUEST_CONCURRENCY", 4, 1, 12)
    http_timeout_seconds: int = _int("HTTP_TIMEOUT_SECONDS", 12, 3, 60)
    candle_limit: int = _int("CANDLE_LIMIT", 80, 60, 300)
    max_data_age_seconds: int = _int("MAX_DATA_AGE_SECONDS", 900, 60, 7200)
    max_signal_price_drift_pct: float = _float("MAX_SIGNAL_PRICE_DRIFT_PCT", 0.75, 0.1, 5.0)
    auto_scan: bool = _bool("AUTO_SCAN", False)
    paper_equity_usdt: float = _float("PAPER_EQUITY_USDT", 10000.0, 100.0, 10_000_000.0)
    max_risk_per_trade_pct: float = _float("MAX_RISK_PER_TRADE_PCT", 0.5, 0.1, 1.0)
    max_daily_loss_pct: float = _float("MAX_DAILY_LOSS_PCT", 2.0, 0.5, 5.0)
    max_drawdown_pct: float = _float("MAX_DRAWDOWN_PCT", 8.0, 1.0, 25.0)
    max_position_size_pct: float = _float("MAX_POSITION_SIZE_PCT", 10.0, 1.0, 20.0)
    max_open_positions: int = _int("MAX_OPEN_POSITIONS", 5, 1, 20)
    max_portfolio_risk_pct: float = _float("MAX_PORTFOLIO_RISK_PCT", 1.5, 0.25, 5.0)
    paper_fee_bps: float = _float("PAPER_FEE_BPS", 5.0, 1.0, 20.0)
    paper_slippage_bps: float = _float("PAPER_SLIPPAGE_BPS", 3.0, 0.0, 50.0)
    paper_max_leverage: float = _float("PAPER_MAX_LEVERAGE", 1.0, 1.0, 3.0)
    auth_enabled: bool = _bool("AUTH_ENABLED", False)
    cookie_secure: bool = _bool("COOKIE_SECURE", False)
    trusted_proxy_tls: bool = _bool("TRUST_PROXY_TLS", False)
    trusted_proxy_ips: str = os.getenv("TRUSTED_PROXY_IPS", "127.0.0.1")
    session_secret: str = os.getenv("SESSION_SECRET", "")
    session_ttl_hours: int = _int("SESSION_TTL_HOURS", 12, 1, 72)
    identity_database_path: Path = Path(os.getenv("IDENTITY_DATABASE_PATH", "./data/system.sqlite3"))
    tenant_data_dir: Path = Path(os.getenv("TENANT_DATA_DIR", "./data/tenants"))
    backup_dir: Path = Path(os.getenv("BACKUP_DIR", "./backups"))
    backup_retention_count: int = _int("BACKUP_RETENTION_COUNT", 14, 1, 365)
    backup_enabled: bool = _bool("BACKUP_ENABLED", False)
    backup_interval_seconds: int = _int("BACKUP_INTERVAL_SECONDS", 86400, 3600, 604800)
    metrics_enabled: bool = _bool("METRICS_ENABLED", True)
    require_verified_derivative_tiers: bool = _bool("REQUIRE_VERIFIED_DERIVATIVE_TIERS", False)
    binance_api_key: str = os.getenv("BINANCE_API_KEY", "")
    binance_api_secret: str = os.getenv("BINANCE_API_SECRET", "")


settings = Settings()
