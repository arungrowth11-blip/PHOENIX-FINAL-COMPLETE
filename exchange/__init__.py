# exchange — PHOENIX FINAL exchange layer
# ---------------------------------------------------------------------------
# Canonical exchange identities and exchange status values.
#
# Exchange priority:
#   Bybit > Binance > OKX

from __future__ import annotations

from enum import Enum


class ExchangeName(str, Enum):
    """Canonical exchange identifiers."""

    BYBIT = "bybit"
    BINANCE = "binance"
    OKX = "okx"


class ExchangeStatus(str, Enum):
    """Operational status values for one exchange."""

    OK = "ok"
    COOLDOWN = "cooling"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"
    FAILURE = "failure"


BYBIT = ExchangeName.BYBIT
BINANCE = ExchangeName.BINANCE
OKX = ExchangeName.OKX


__all__ = [
    "ExchangeName",
    "ExchangeStatus",
    "BYBIT",
    "BINANCE",
    "OKX",
]
