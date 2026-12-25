# exchange/okx.py — PHOENIX OKX SWAP adapter
# ---------------------------------------------------------------------------
# Public endpoints used:
#   GET /api/v5/public/instruments?instType=SWAP
#   GET /api/v5/market/tickers?instType=SWAP
#   GET /api/v5/market/candles?instId=...&bar=...&limit=300
#   GET /api/v5/public/open-interest?instType=SWAP&instId=...
#   GET /api/v5/public/time
#
# Important:
# - OKX SWAP volume fields are NOT quote-USDT fields on the ticker endpoint.
# - oi is native contract OI.
# - oiUsd is USD-denominated OI, not USDT.
# - No USD -> USDT conversion is performed.
# - Only completed candles (confirm=1) enter the canonical OHLCV stream.
# - HTTP/rate-limit/cooldown handling is inherited from BaseAdapter.

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

from core.outcomes import Outcome
from data.validator import validate_ohlcv
from exchange.adapter import BaseAdapter, ExchangeName
from exchange.symbol import canonical_symbol


__all__ = [
    "OKX_BASE",
    "OKX_TIMEFRAME_MAP",
    "OkxAdapter",
]


OKX_BASE = "https://www.okx.com/api/v5"


OKX_TIMEFRAME_MAP: Dict[str, str] = {
    "5m": "5m",
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
}


TIMEFRAME_SECONDS: Dict[str, int] = {
    "5m": 5 * 60,
    "15m": 15 * 60,
    "1h": 60 * 60,
    "4h": 4 * 60 * 60,
}


def _float_or_none(value: Any) -> Optional[float]:
    """Return a finite float or None."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(result):
        return None

    return result


def _positive_float(value: Any) -> Optional[float]:
    """Return a finite positive float or None."""
    result = _float_or_none(value)
    if result is None or result <= 0.0:
        return None
    return result


def _non_negative_float(value: Any) -> Optional[float]:
    """Return a finite non-negative float or None."""
    result = _float_or_none(value)
    if result is None or result < 0.0:
        return None
    return result


def _epoch_seconds(value: Any) -> Optional[float]:
    """Convert OKX millisecond epoch timestamp to UTC epoch seconds."""
    result = _float_or_none(value)
    if result is None or result <= 0.0:
        return None

    return result / 1000.0


def _text(value: Any) -> Optional[str]:
    """Return a non-empty string or None."""
    if not isinstance(value, str):
        return None

    value = value.strip()
    return value or None


def _is_usdt_swap(inst_id: Optional[str]) -> bool:
    """Return True only for USDT-margined perpetual SWAP IDs."""
    if not inst_id:
        return False

    parts = inst_id.split("-")
    return (
        len(parts) == 3
        and parts[1] == "USDT"
        and parts[2] == "SWAP"
    )


def _to_okx_symbol(symbol: str, adapter: BaseAdapter) -> str:
    """
    Convert a PHOENIX symbol into an OKX USDT SWAP instrument ID.

    Accepted examples:
        BTC-USDT-SWAP -> BTC-USDT-SWAP
        BTC-USDT      -> BTC-USDT-SWAP
        BTCUSDT       -> BTC-USDT-SWAP

    No non-USDT instrument is accepted.
    """
    value = symbol.strip()

    if _is_usdt_swap(value):
        return value

    parts = value.split("-")

    if len(parts) == 2 and parts[1] == "USDT" and parts[0]:
        return f"{parts[0]}-USDT-SWAP"

    if "-" not in value and value.endswith("USDT") and len(value) > 4:
        return f"{value[:-4]}-USDT-SWAP"

    candidate = canonical_symbol(value, adapter.name)

    if _is_usdt_swap(candidate):
        return candidate

    parts = candidate.split("-")
    if len(parts) == 2 and parts[1] == "USDT" and parts[0]:
        return f"{parts[0]}-USDT-SWAP"

    if "-" not in candidate and candidate.endswith("USDT") and len(candidate) > 4:
        return f"{candidate[:-4]}-USDT-SWAP"

    raise ValueError(f"unsupported OKX symbol: {symbol!r}")


def _is_control_marker(payload: Mapping[str, Any]) -> bool:
    """
    BaseAdapter uses explicit markers for local cooldown/rate-limit states.

    These are not exchange failures and therefore must not increment the
    exchange failure counter.
    """
    return bool(
        payload.get("_cooldown") or payload.get("_rate_limited")
    )


def _api_payload_ok(payload: Optional[Mapping[str, Any]]) -> bool:
    """Return True only for a normal OKX success envelope."""
    if payload is None:
        return False

    if _is_control_marker(payload):
        return False

    if payload.get("error"):
        return False

    return payload.get("code") == "0"


class OkxAdapter(BaseAdapter):
    """Canonical public-market-data adapter for OKX USDT SWAP contracts."""

    def __init__(self) -> None:
        super().__init__(ExchangeName.OKX)

    async def get_instruments(self) -> List[Dict[str, Any]]:
        """
        Return live linear USDT-margined perpetual instruments.

        Filtering is deliberately fail-closed:
        - instType must be SWAP
        - state must be live
        - settleCcy must be USDT
        - ctType must be linear
        - instrument ID must be BASE-USDT-SWAP
        """
        url = f"{OKX_BASE}/public/instruments"
        params = {"instType": "SWAP"}

        payload = await self._get(url, params)

        if payload is None:
            self.record_failure()
            return []

        if _is_control_marker(payload):
            return []

        if not _api_payload_ok(payload):
            self.record_failure()
            return []

        rows = payload.get("data")
        if not isinstance(rows, list):
            self.record_failure()
            return []

        instruments: List[Dict[str, Any]] = []

        for raw in rows:
            if not isinstance(raw, Mapping):
                continue

            inst_id = _text(raw.get("instId"))
            if not _is_usdt_swap(inst_id):
                continue

            if raw.get("instType") not in (None, "SWAP"):
                continue

            if raw.get("state") != "live":
                continue

            if raw.get("settleCcy") != "USDT":
                continue

            if raw.get("ctType") != "linear":
                continue

            assert inst_id is not None

            parts = inst_id.split("-")
            if len(parts) != 3:
                continue

            base_asset = parts[0]
            quote_asset = parts[1]

            try:
                canonical = canonical_symbol(inst_id, self.name)
            except (KeyError, ValueError):
                continue

            instrument: Dict[str, Any] = {
                "symbol": canonical,
                "exchange_symbol": inst_id,
                "exchange": self.name.value,
                "base_asset": base_asset,
                "quote_asset": quote_asset,
                "settle_currency": raw.get("settleCcy"),
                "instrument_type": raw.get("instType"),
                "contract_type": raw.get("ctType"),
                "status": raw.get("state"),
                "is_perpetual": True,
                "is_linear": True,
                "tick_size": _positive_float(raw.get("tickSz")),
                "lot_size": _positive_float(raw.get("lotSz")),
                "min_size": _positive_float(raw.get("minSz")),
                "contract_value": _positive_float(raw.get("ctVal")),
                "contract_value_currency": raw.get("ctValCcy"),
                "max_leverage": _positive_float(raw.get("lever")),
                "instrument_timestamp": _epoch_seconds(
                    raw.get("listTime")
                ),
            }

            instruments.append(instrument)

        self.record_success()
        return instruments

    async def get_tickers(self) -> Dict[str, Any]:
        """
        Return canonical ticker mapping for live USDT SWAP contracts.

        OKX SWAP ticker volume:
        - vol24h = number of contracts
        - volCcy24h = amount in base currency

        Neither field is treated as quote-volume-USDT.
        """
        url = f"{OKX_BASE}/market/tickers"
        params = {"instType": "SWAP"}

        payload = await self._get(url, params)

        if payload is None:
            self.record_failure()
            return {}

        if _is_control_marker(payload):
            return {}

        if not _api_payload_ok(payload):
            self.record_failure()
            return {}

        rows = payload.get("data")
        if not isinstance(rows, list):
            self.record_failure()
            return {}

        result: Dict[str, Any] = {}

        for raw in rows:
            if not isinstance(raw, Mapping):
                continue

            inst_id = _text(raw.get("instId"))
            if not _is_usdt_swap(inst_id):
                continue

            assert inst_id is not None

            try:
                canonical = canonical_symbol(inst_id, self.name)
            except (KeyError, ValueError):
                continue

            last_price = _positive_float(raw.get("last"))
            if last_price is None:
                continue

            exchange_timestamp = _epoch_seconds(raw.get("ts"))
            if exchange_timestamp is None:
                continue

            volume_24h = _non_negative_float(raw.get("vol24h"))
            volume_currency_24h = _non_negative_float(
                raw.get("volCcy24h")
            )

            if volume_24h is None:
                continue

            ticker: Dict[str, Any] = {
                "symbol": canonical,
                "exchange_symbol": inst_id,
                "last_price": last_price,
                "volume_24h": volume_24h,
                "exchange_timestamp": exchange_timestamp,
            }

            bid_price = _positive_float(raw.get("bidPx"))
            if bid_price is not None:
                ticker["bid_price"] = bid_price

            ask_price = _positive_float(raw.get("askPx"))
            if ask_price is not None:
                ticker["ask_price"] = ask_price

            if volume_currency_24h is not None:
                ticker["volume_currency_24h"] = volume_currency_24h

            # Intentionally NOT setting:
            #   quote_volume_usdt_24h
            #
            # OKX ticker volCcy24h is base-currency quantity for derivatives,
            # not quote-USDT value.

            result[canonical] = ticker

        self.record_success()
        return result

    async def get_ohlcv(
        self,
        symbol: str,
        timeframe: str,
    ) -> List[Dict[str, Any]]:
        """
        Return validated, ascending, completed OHLCV candles.

        OKX returns:
            [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]

        The REST response is commonly newest-first, therefore output is
        sorted oldest-to-newest before validation.
        """
        bar = OKX_TIMEFRAME_MAP.get(timeframe)
        interval_seconds = TIMEFRAME_SECONDS.get(timeframe)

        if bar is None or interval_seconds is None:
            return []

        try:
            exchange_symbol = _to_okx_symbol(symbol, self)
        except (KeyError, ValueError):
            return []

        url = f"{OKX_BASE}/market/candles"
        params = {
            "instId": exchange_symbol,
            "bar": bar,
            "limit": 300,
        }

        payload = await self._get(url, params)

        if payload is None:
            self.record_failure()
            return []

        if _is_control_marker(payload):
            return []

        if not _api_payload_ok(payload):
            self.record_failure()
            return []

        rows = payload.get("data")
        if not isinstance(rows, list):
            self.record_failure()
            return []

        candles: List[Dict[str, Any]] = []

        for raw in rows:
            if not isinstance(raw, Sequence):
                continue

            if len(raw) < 9:
                continue

            # OKX:
            # [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
            open_time = _epoch_seconds(raw[0])
            open_price = _positive_float(raw[1])
            high_price = _positive_float(raw[2])
            low_price = _positive_float(raw[3])
            close_price = _positive_float(raw[4])
            volume = _non_negative_float(raw[5])
            quote_volume = _non_negative_float(raw[7])

            # confirm=1 means completed. We never allow the currently forming
            # candle into the PHOENIX confirmed-data stream.
            confirmed = str(raw[8]) == "1"

            if not confirmed:
                continue

            if (
                open_time is None
                or open_price is None
                or high_price is None
                or low_price is None
                or close_price is None
                or volume is None
                or quote_volume is None
            ):
                continue

            if high_price < max(open_price, close_price):
                continue

            if low_price > min(open_price, close_price):
                continue

            if high_price < low_price:
                continue

            close_time = open_time + float(interval_seconds)

            candles.append(
                {
                    "open_time": open_time,
                    "close_time": close_time,
                    "timestamp": open_time,
                    "open": open_price,
                    "high": high_price,
                    "low": low_price,
                    "close": close_price,
                    "volume": volume,
                    "quote_volume_usdt": quote_volume,
                    "exchange_timestamp": open_time,
                    "confirmed": True,
                }
            )

        if not candles:
            self.record_failure()
            return []

        candles.sort(key=lambda row: float(row["open_time"]))

        # Defensive duplicate elimination after sorting.
        unique: List[Dict[str, Any]] = []
        seen: set[float] = set()

        for candle in candles:
            timestamp = float(candle["open_time"])
            if timestamp in seen:
                continue

            seen.add(timestamp)
            unique.append(candle)

        if validate_ohlcv(unique) is not Outcome.OK:
            self.record_failure()
            return []

        self.record_success()
        return unique

    async def get_open_interest(self, symbol: str) -> Dict[str, Any]:
        """
        Return authoritative OKX open interest.

        Canonical fields:
        - open_interest_native: contracts
        - open_interest_usd: USD notional
        - open_interest_usdt: explicitly None

        We do NOT convert USD to USDT implicitly.
        """
        try:
            exchange_symbol = _to_okx_symbol(symbol, self)
        except (KeyError, ValueError):
            return {}

        url = f"{OKX_BASE}/public/open-interest"
        params = {
            "instType": "SWAP",
            "instId": exchange_symbol,
        }

        payload = await self._get(url, params)

        if payload is None:
            self.record_failure()
            return {}

        if _is_control_marker(payload):
            return {}

        if not _api_payload_ok(payload):
            self.record_failure()
            return {}

        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            self.record_failure()
            return {}

        raw = rows[0]
        if not isinstance(raw, Mapping):
            self.record_failure()
            return {}

        native_oi = _positive_float(raw.get("oi"))
        usd_oi = _positive_float(raw.get("oiUsd"))
        oi_ccy = _text(raw.get("oiCcy"))
        exchange_timestamp = _epoch_seconds(raw.get("ts"))

        if native_oi is None or exchange_timestamp is None:
            self.record_failure()
            return {}

        result: Dict[str, Any] = {
            "symbol": exchange_symbol,
            "open_interest_native": native_oi,
            "open_interest_contracts": native_oi,
            "open_interest_usdt": None,
            "open_interest_usd": usd_oi,
            "open_interest_ccy": oi_ccy,
            "exchange_timestamp": exchange_timestamp,
        }

        self.record_success()
        return result

    async def get_server_time(self) -> float:
        """Return OKX server time as UTC epoch seconds."""
        url = f"{OKX_BASE}/public/time"
        payload = await self._get(url, {})

        if payload is None:
            self.record_failure()
            return 0.0

        if _is_control_marker(payload):
            return 0.0

        if not _api_payload_ok(payload):
            self.record_failure()
            return 0.0

        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            self.record_failure()
            return 0.0

        first = rows[0]
        if not isinstance(first, Mapping):
            self.record_failure()
            return 0.0

        timestamp = _epoch_seconds(first.get("ts"))
        if timestamp is None:
            self.record_failure()
            return 0.0

        self.record_success()
        return timestamp
