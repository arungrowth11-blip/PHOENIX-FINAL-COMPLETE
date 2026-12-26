from __future__ import annotations

from app.config import Settings
from app.exchange.base import PublicExchange
from app.exchange.binance_futures import BinanceFuturesPublic
from app.exchange.bybit import BybitLinearPublic
from app.exchange.okx import OKXSwapPublic


def build_exchange(name: str, settings: Settings) -> PublicExchange:
    key = name.strip().upper()
    args = (settings.http_timeout_seconds, settings.request_concurrency)
    if key == "BINANCE":
        return BinanceFuturesPublic(settings.binance_base_url, *args)
    if key == "BYBIT":
        return BybitLinearPublic(settings.bybit_base_url, *args)
    if key == "OKX":
        return OKXSwapPublic(settings.okx_base_url, *args)
    raise ValueError(f"unsupported exchange in priority list: {name}")
