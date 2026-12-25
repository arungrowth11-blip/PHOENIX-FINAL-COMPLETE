# exchange/symbol.py — Canonical symbol normalization
# ---------------------------------------------------------------------------
# Canonical:
#   BTCUSDT        -> BTC/USDT
#   BTC-USDT-SWAP  -> BTC/USDT
#
# Reverse:
#   BTC/USDT
#     Bybit   -> BTCUSDT
#     Binance -> BTCUSDT
#     OKX     -> BTC-USDT-SWAP

from __future__ import annotations

import re
from typing import Dict

from exchange import ExchangeName


_canonical_to_exchange: Dict[str, Dict[ExchangeName, str]] = {}


def _compact_to_canonical(symbol: str) -> str:
    """Convert compact BASEQUOTE symbols into BASE/QUOTE."""
    for quote in ("USDT", "USDC", "USD"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[: -len(quote)]

            if base:
                return f"{base}/{quote}"

    return ""


def canonical_symbol(raw: str, exchange: ExchangeName) -> str:
    """Normalize an exchange symbol into BASE/QUOTE."""
    if not isinstance(raw, str):
        return ""

    symbol = raw.strip().upper()

    if not symbol:
        return ""

    if exchange is ExchangeName.OKX:
        match = re.fullmatch(
            r"([A-Z0-9]+)-(USDT|USDC|USD)-SWAP",
            symbol,
        )

        if match:
            return f"{match.group(1)}/{match.group(2)}"

        return ""

    if "/" in symbol:
        parts = symbol.split("/")

        if len(parts) == 2 and all(parts):
            return f"{parts[0]}/{parts[1]}"

        return ""

    return _compact_to_canonical(symbol)


def normalize_symbol(
    canonical: str,
    exchange: ExchangeName,
) -> str:
    """Convert BASE/QUOTE into exchange-specific perpetual format."""
    if not isinstance(canonical, str):
        return ""

    symbol = canonical.strip().upper()
    parts = symbol.split("/")

    if len(parts) != 2:
        return ""

    base, quote = parts

    if not base or not quote:
        return ""

    if exchange is ExchangeName.OKX:
        return f"{base}-{quote}-SWAP"

    if exchange in (ExchangeName.BYBIT, ExchangeName.BINANCE):
        return f"{base}{quote}"

    return ""


def register_symbol_mapping(
    canonical: str,
    exchange: ExchangeName,
    exchange_symbol: str,
) -> None:
    """Register one deterministic canonical/exchange symbol mapping."""
    if not canonical or not exchange_symbol:
        return

    exchange_map = _canonical_to_exchange.setdefault(canonical, {})
    exchange_map[exchange] = exchange_symbol


def get_registered_symbol(
    canonical: str,
    exchange: ExchangeName,
) -> str:
    """Return a registered symbol or empty string."""
    return _canonical_to_exchange.get(canonical, {}).get(exchange, "")
