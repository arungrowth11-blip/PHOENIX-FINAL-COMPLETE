# exchange/bybit.py — Bybit linear perpetual market adapter
# ---------------------------------------------------------------------------
# Public market-data endpoints:
#   /v5/market/tickers
#   /v5/market/kline
#   /v5/market/instruments-info
#   /v5/market/open-interest
#   /v5/market/time
#
# Canonical PHOENIX fields:
#   quote_volume_usdt_24h
#   open_interest_usdt
#   open_interest_native
#
# Fail-closed:
#   malformed/unavailable data is never manufactured.

from __future__ import annotations

import asyncio
import math
from typing import Any, Dict, List, Optional

from exchange.adapter import BaseAdapter
from exchange import ExchangeName
from exchange.rate_limiter import get_rate_limiter
from exchange.retry import (
    MAX_INTERNAL_RETRIES,
    is_cooldown,
    is_rate_limited,
    should_increment_counter,
    should_retry,
)
from exchange.symbol import canonical_symbol, normalize_symbol


BYBIT_BASE = "https://api.bybit.com"

BYBIT_TIMEFRAME_MAP: Dict[str, str] = {
    "5m": "5",
    "15m": "15",
    "1h": "60",
    "4h": "240",
}

BYBIT_TIMEFRAME_SECONDS: Dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
}

RAW_KLINE_LIMIT: int = 250
INSTRUMENT_LIMIT: int = 1000

RETRY_BACKOFF_SECONDS: tuple[float, ...] = (
    0.25,
    0.50,
    1.00,
)

RATE_LIMIT_POLL_SECONDS: float = 0.05
RATE_LIMIT_MAX_WAIT_SECONDS: float = 5.0


def _finite_float(value: Any) -> Optional[float]:
    """Convert a value to a finite float, otherwise None."""
    if isinstance(value, bool):
        return None

    try:
        result = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(result):
        return None

    return result


def _positive_float(value: Any) -> Optional[float]:
    """Convert a value to a strictly positive finite float."""
    result = _finite_float(value)

    if result is None or result <= 0:
        return None

    return result


def _non_negative_float(value: Any) -> Optional[float]:
    """Convert a value to a finite non-negative float."""
    result = _finite_float(value)

    if result is None or result < 0:
        return None

    return result


def _epoch_seconds(value: Any) -> Optional[float]:
    """Normalize Bybit epoch milliseconds/seconds into seconds."""
    result = _finite_float(value)

    if result is None or result < 0:
        return None

    if result >= 1_000_000_000_000:
        result /= 1000.0

    return result


class BybitAdapter(BaseAdapter):
    """Bybit linear USDT/USDC perpetual market adapter."""

    def __init__(self) -> None:
        super().__init__(ExchangeName.BYBIT)
        self.set_rate_limiter(get_rate_limiter(self.name))

    # ------------------------------------------------------------------
    # Internal HTTP/retry layer
    # ------------------------------------------------------------------

    async def _request_with_retry(
        self,
        url: str,
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Perform a Bybit request with controlled internal retries."""
        last_result: Dict[str, Any] = {"error": "request_failed"}
        rate_limit_waited = 0.0

        for attempt in range(MAX_INTERNAL_RETRIES + 1):
            if not self.can_request():
                return {"_cooldown": True}

            result = await super()._get(url, params)

            if result is None:
                result = {"error": "no_response"}

            last_result = result

            if is_cooldown(result):
                return result

            if is_rate_limited(result):
                if rate_limit_waited >= RATE_LIMIT_MAX_WAIT_SECONDS:
                    return result

                await asyncio.sleep(RATE_LIMIT_POLL_SECONDS)
                rate_limit_waited += RATE_LIMIT_POLL_SECONDS
                continue

            # HTTP/transport failure.
            if result.get("error") is not None:
                if should_retry(result, attempt):
                    backoff = RETRY_BACKOFF_SECONDS[
                        min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)
                    ]
                    await asyncio.sleep(backoff)
                    continue

                if should_increment_counter(result, attempt):
                    self.record_failure()

                return result

            # Bybit application-level failure.
            ret_code = result.get("retCode")

            if ret_code != 0:
                api_failure: Dict[str, Any] = {
                    "error": f"bybit_retcode:{ret_code}",
                    "retMsg": result.get("retMsg", ""),
                }
                last_result = api_failure

                if should_retry(api_failure, attempt):
                    backoff = RETRY_BACKOFF_SECONDS[
                        min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)
                    ]
                    await asyncio.sleep(backoff)
                    continue

                if should_increment_counter(api_failure, attempt):
                    self.record_failure()

                return api_failure

            self.record_success()
            return result

        # Defensive final gate.
        if should_increment_counter(last_result, MAX_INTERNAL_RETRIES):
            self.record_failure()

        return last_result

    # ------------------------------------------------------------------
    # Instruments
    # ------------------------------------------------------------------

    async def get_instruments(
        self,
    ) -> Dict[str, Dict[str, Any]]:
        """Load all Trading linear perpetual instruments with pagination."""
        url = f"{BYBIT_BASE}/v5/market/instruments-info"
        cursor: Optional[str] = None
        instruments: Dict[str, Dict[str, Any]] = {}

        while True:
            params: Dict[str, Any] = {
                "category": "linear",
                "status": "Trading",
                "limit": INSTRUMENT_LIMIT,
            }

            if cursor:
                params["cursor"] = cursor

            data = await self._request_with_retry(url, params)

            if "error" in data or data.get("_rate_limited") is True:
                return {}

            result = data.get("result")

            if not isinstance(result, dict):
                self.record_failure()
                return {}

            rows = result.get("list")

            if not isinstance(rows, list):
                self.record_failure()
                return {}

            for row in rows:
                if not isinstance(row, dict):
                    continue

                raw_symbol = row.get("symbol")

                if not isinstance(raw_symbol, str):
                    continue

                if row.get("status") != "Trading":
                    continue

                if row.get("quoteCoin") != "USDT":
                    continue

                if row.get("contractType") != "LinearPerpetual":
                    continue

                canonical = canonical_symbol(
                    raw_symbol,
                    ExchangeName.BYBIT,
                )

                if not canonical:
                    continue

                instruments[canonical] = {
                    "symbol": canonical,
                    "exchange_symbol": raw_symbol,
                    "status": row.get("status"),
                    "contract_type": row.get("contractType"),
                    "base_coin": row.get("baseCoin"),
                    "quote_coin": row.get("quoteCoin"),
                    "settle_coin": row.get("settleCoin"),
                    "source_exchange": ExchangeName.BYBIT.value,
                }

            next_cursor = result.get("nextPageCursor")

            if not isinstance(next_cursor, str) or not next_cursor:
                break

            cursor = next_cursor

        return instruments

    # ------------------------------------------------------------------
    # Tickers
    # ------------------------------------------------------------------

    async def get_tickers(self) -> Dict[str, Any]:
        """Return canonical ticker map for all Bybit linear contracts.

        Important mapping:
            turnover24h       -> quote_volume_usdt_24h
            openInterestValue -> open_interest_usdt
            openInterest      -> open_interest_native
        """
        url = f"{BYBIT_BASE}/v5/market/tickers"
        params: Dict[str, Any] = {"category": "linear"}

        data = await self._request_with_retry(url, params)

        if "error" in data or data.get("_rate_limited") is True:
            return {}

        result = data.get("result")

        if not isinstance(result, dict):
            self.record_failure()
            return {}

        rows = result.get("list")

        if not isinstance(rows, list):
            self.record_failure()
            return {}

        response_time = _epoch_seconds(data.get("time"))

        tickers: Dict[str, Any] = {}

        for row in rows:
            if not isinstance(row, dict):
                continue

            raw_symbol = row.get("symbol")

            if not isinstance(raw_symbol, str):
                continue

            canonical = canonical_symbol(
                raw_symbol,
                ExchangeName.BYBIT,
            )

            if not canonical:
                continue

            last_price = _positive_float(row.get("lastPrice"))

            if last_price is None:
                continue

            ticker: Dict[str, Any] = {
                "symbol": canonical,
                "exchange_symbol": raw_symbol,
                "source_exchange": ExchangeName.BYBIT.value,
                "last_price": last_price,
                "mark_price": _positive_float(row.get("markPrice")),
                "index_price": _positive_float(row.get("indexPrice")),
                "bid_price": _positive_float(row.get("bid1Price")),
                "ask_price": _positive_float(row.get("ask1Price")),
                "bid_size": _non_negative_float(row.get("bid1Size")),
                "ask_size": _non_negative_float(row.get("ask1Size")),
                "quote_volume_usdt_24h": _non_negative_float(
                    row.get("turnover24h")
                ),
                "volume_24h": _non_negative_float(row.get("volume24h")),
                "open_interest_native": _non_negative_float(
                    row.get("openInterest")
                ),
                "open_interest_usdt": _non_negative_float(
                    row.get("openInterestValue")
                ),
                "single_open_interest_native": _non_negative_float(
                    row.get("singleOpenInterest")
                ),
                "funding_rate": _finite_float(row.get("fundingRate")),
                "next_funding_time": _epoch_seconds(
                    row.get("nextFundingTime")
                ),
                "exchange_timestamp": response_time,
            }

            tickers[canonical] = ticker

        if not tickers:
            self.record_failure()
            return {}

        return tickers

    # ------------------------------------------------------------------
    # OHLCV
    # ------------------------------------------------------------------

    async def get_ohlcv(
        self,
        symbol: str,
        timeframe: str,
    ) -> List[Dict[str, Any]]:
        """Return up to 250 raw canonical candles in ascending time order."""
        interval = BYBIT_TIMEFRAME_MAP.get(timeframe)
        timeframe_seconds = BYBIT_TIMEFRAME_SECONDS.get(timeframe)

        if interval is None or timeframe_seconds is None:
            return []

        canonical = canonical_symbol(
            symbol,
            ExchangeName.BYBIT,
        )

        if not canonical:
            return []

        exchange_symbol = normalize_symbol(
            canonical,
            ExchangeName.BYBIT,
        )

        if not exchange_symbol:
            return []

        url = f"{BYBIT_BASE}/v5/market/kline"

        params: Dict[str, Any] = {
            "category": "linear",
            "symbol": exchange_symbol,
            "interval": interval,
            "limit": RAW_KLINE_LIMIT,
        }

        data = await self._request_with_retry(url, params)

        if "error" in data or data.get("_rate_limited") is True:
            return []

        result = data.get("result")

        if not isinstance(result, dict):
            self.record_failure()
            return []

        raw_rows = result.get("list")

        if not isinstance(raw_rows, list):
            self.record_failure()
            return []

        candles: List[Dict[str, Any]] = []

        for row in raw_rows:
            if not isinstance(row, list) or len(row) < 6:
                continue

            open_time = _epoch_seconds(row[0])
            open_price = _positive_float(row[1])
            high = _positive_float(row[2])
            low = _positive_float(row[3])
            close = _positive_float(row[4])
            volume = _non_negative_float(row[5])

            if (
                open_time is None
                or open_price is None
                or high is None
                or low is None
                or close is None
                or volume is None
            ):
                continue

            if high < max(open_price, close):
                continue

            if low > min(open_price, close):
                continue

            if high < low:
                continue

            close_time = open_time + float(timeframe_seconds)

            candles.append(
                {
                    "open_time": open_time,
                    "close_time": close_time,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": volume,
                    "source_exchange": ExchangeName.BYBIT.value,
                    "symbol": canonical,
                    "timeframe": timeframe,
                }
            )

        candles.sort(key=lambda candle: candle["open_time"])

        return candles

    # ------------------------------------------------------------------
    # Open Interest
    # ------------------------------------------------------------------

    async def get_open_interest(
        self,
        symbol: str,
    ) -> Dict[str, Any]:
        """Return latest Bybit native open interest.

        Bybit's openInterest endpoint is native/base-asset sized.
        open_interest_usdt MUST come from the ticker's openInterestValue.
        This method never derives USDT OI from native OI.
        """
        canonical = canonical_symbol(
            symbol,
            ExchangeName.BYBIT,
        )

        if not canonical:
            return {}

        exchange_symbol = normalize_symbol(
            canonical,
            ExchangeName.BYBIT,
        )

        if not exchange_symbol:
            return {}

        url = f"{BYBIT_BASE}/v5/market/open-interest"

        params: Dict[str, Any] = {
            "category": "linear",
            "symbol": exchange_symbol,
            "intervalTime": "5min",
            "limit": 1,
        }

        data = await self._request_with_retry(url, params)

        if "error" in data or data.get("_rate_limited") is True:
            return {}

        result = data.get("result")

        if not isinstance(result, dict):
            self.record_failure()
            return {}

        rows = result.get("list")

        if not isinstance(rows, list) or not rows:
            self.record_failure()
            return {}

        latest: Optional[Dict[str, Any]] = None
        latest_ts: float = -1.0

        for row in rows:
            if not isinstance(row, dict):
                continue

            ts = _epoch_seconds(row.get("timestamp"))

            if ts is None:
                continue

            if ts > latest_ts:
                latest = row
                latest_ts = ts

        if latest is None:
            self.record_failure()
            return {}

        oi_native = _non_negative_float(
            latest.get("openInterest")
        )

        if oi_native is None:
            self.record_failure()
            return {}

        return {
            "symbol": canonical,
            "exchange_symbol": exchange_symbol,
            "source_exchange": ExchangeName.BYBIT.value,
            "open_interest_native": oi_native,
            "single_open_interest_native": _non_negative_float(
                latest.get("singleOpenInterest")
            ),
            "exchange_timestamp": latest_ts,
        }

    # ------------------------------------------------------------------
    # Server time
    # ------------------------------------------------------------------

    async def get_server_time(self) -> float:
        """Return trusted Bybit server time in epoch seconds."""
        url = f"{BYBIT_BASE}/v5/market/time"
        params: Dict[str, Any] = {}

        data = await self._request_with_retry(url, params)

        if "error" in data or data.get("_rate_limited") is True:
            return 0.0

        result = data.get("result")

        if not isinstance(result, dict):
            self.record_failure()
            return 0.0

        timestamp = _epoch_seconds(result.get("timeSecond"))

        if timestamp is None:
            self.record_failure()
            return 0.0

        return timestamp
