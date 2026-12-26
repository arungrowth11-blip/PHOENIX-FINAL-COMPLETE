from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Market:
    exchange: str
    symbol: str                 # canonical symbol, e.g. BTCUSDT
    exchange_symbol: str       # native instrument identifier
    base: str
    quote: str
    quote_volume_24h: float
    last_price: float
    bid: float | None = None
    ask: float | None = None
    observed_at_ms: int | None = None
    last_price_exact: str | None = None
    bid_exact: str | None = None
    ask_exact: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Candle:
    open_time_ms: int
    close_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float | None
    confirmed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ExchangeHealth:
    exchange: str
    available: bool
    server_time_ms: int | None
    latency_ms: float | None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
