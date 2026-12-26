from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True)
class MarketDecision:
    symbol: str
    exchange: str
    decision: str
    side: str | None
    score: int
    last_price: float | None
    rsi_30m: float | None
    atr_pct_30m: float | None
    atr_abs_30m: float | None
    suggested_stop: float | None
    suggested_target: float | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ScanReport:
    scan_id: str
    status: str
    started_at: str
    completed_at: str
    exchange: str | None
    symbols_requested: int
    symbols_scanned: int
    candidates: int
    decisions: list[MarketDecision]
    errors: list[str]
    exchange_health: list[dict[str, Any]]
    duration_ms: int
    orders_submitted: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "scan_id": self.scan_id, "status": self.status,
            "started_at": self.started_at, "completed_at": self.completed_at,
            "exchange": self.exchange, "symbols_requested": self.symbols_requested,
            "symbols_scanned": self.symbols_scanned, "candidates": self.candidates,
            "decisions": [item.to_dict() for item in self.decisions],
            "errors": self.errors, "exchange_health": self.exchange_health,
            "duration_ms": self.duration_ms, "orders_submitted": 0,
            "execution_mode": "READ_ONLY_RESEARCH",
        }
