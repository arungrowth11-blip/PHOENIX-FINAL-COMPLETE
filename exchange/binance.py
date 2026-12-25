# exchange/binance.py — Binance USDⓈ-M perpetual market adapter
# ---------------------------------------------------------------------------
# Read-only public market data.
#
# Canonical fields:
#   quote_volume_usdt_24h
#   open_interest_native
#   open_interest_usdt
#
# No OI-USDT inference from native OI is performed.

from __future__ import annotations

import asyncio
import math
from typing import Any, Dict, List, Optional

from exchange import ExchangeName
from exchange.adapter import BaseAdapter
from exchange.retry import (
    MAX_INTERNAL_RETRIES,
    is_cooldown,
    is_rate_limited,
    should_increment_counter,
    should_retry,
)
from exchange.symbol import canonical_symbol, normalize_symbol


BINANCE_BASE = "https://fapi.binance.com"

BINANCE_TIMEFRAME_MAP: Dict[str, str] = {
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "4h",
}

BINANCE_TIMEFRAME_SECONDS: Dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
}

EXCHANGE_INFO_WEIGHT = 1
TICKER_24H_ALL_WEIGHT = 40
BOOK_TICKER_ALL_WEIGHT = 5
KLINE_WEIGHT = 1
OPEN_INTEREST_WEIGHT = 1
OPEN_INTEREST_HIST_WEIGHT = 1
SERVER_TIME_WEIGHT = 1
PREMIUM_INDEX_WEIGHT = 1

RAW_KLINE_LIMIT = 250

RETRY_BACKOFF_SECONDS: tuple[float, ...] = (
    0.25,
    0.50,
    1.00,
)

RATE_LIMIT_POLL_SECONDS = 0.05
RATE_LIMIT_MAX_WAIT_SECONDS = 5.0


def _finite_float(value: Any) -> Optional[float]:
    """Return a finite float or None."""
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
    """Return a strictly positive finite float."""
    result = _finite_float(value)

    if result is None or result <= 0:
        return None

    return result


def _non_negative_float(value: Any) -> Optional[float]:
    """Return a finite non-negative float."""
    result = _finite_float(value)

    if result is None or result < 0:
        return None

    return result


def _epoch_seconds(value: Any) -> Optional[float]:
    """Normalize seconds/milliseconds to canonical epoch seconds."""
    result = _finite_float(value)

    if result is None or result < 0:
        return None

    if result >= 1_000_000_000_000:
        result /= 1000.0

    return result


class BinanceAdapter(BaseAdapter):
    """Binance USDⓈ-M perpetual market-data adapter."""

    def __init__(self) -> None:
        super().__init__(ExchangeName.BINANCE)

    async def _request_with_retry(
        self,
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Any:
        """Perform one Binance request with internal retries."""
        last_result: Any = {"error": "request_failed"}
        rate_limit_waited = 0.0

        for attempt in range(MAX_INTERNAL_RETRIES + 1):
            if not self.can_request():
                return {"_cooldown": True}

            result = await super()._get_json(
                url,
                params,
                request_weight=request_weight,
            )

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

            if isinstance(result, dict) and result.get("error") is not None:
                if should_retry(result, attempt):
                    backoff = RETRY_BACKOFF_SECONDS[
                        min(
                            attempt,
                            len(RETRY_BACKOFF_SECONDS) - 1,
                        )
                    ]
                    await asyncio.sleep(backoff)
                    continue

                if should_increment_counter(result, attempt):
                    self.record_failure()

                return result

            self.record_success()
            return result

        if should_increment_counter(
            last_result,
            MAX_INTERNAL_RETRIES,
        ):
            self.record_failure()

        return last_result

    @staticmethod
    def _error_result(data: Any) -> bool:
        """Return True for a transport/cooldown/rate-limit result."""
        if not isinstance(data, dict):
            return False

        return (
            data.get("error") is not None
            or data.get("_rate_limited") is True
            or data.get("_cooldown") is True
        )

    async def get_instruments(self) -> Dict[str, Dict[str, Any]]:
        """Return currently tradable USDT-margined perpetual contracts."""
        url = f"{BINANCE_BASE}/fapi/v1/exchangeInfo"

        data = await self._request_with_retry(
            url,
            {},
            request_weight=EXCHANGE_INFO_WEIGHT,
        )

        if self._error_result(data):
            return {}

        if not isinstance(data, dict):
            return {}

        rows = data.get("symbols")

        if not isinstance(rows, list):
            self.record_failure()
            return {}

        instruments: Dict[str, Dict[str, Any]] = {}

        for row in rows:
            if not isinstance(row, dict):
                continue

            raw_symbol = row.get("symbol")

            if not isinstance(raw_symbol, str):
                continue

            if row.get("status") != "TRADING":
                continue

            if row.get("contractType") != "PERPETUAL":
                continue

            if row.get("quoteAsset") != "USDT":
                continue

            if row.get("marginAsset") != "USDT":
                continue

            canonical = canonical_symbol(
                raw_symbol,
                ExchangeName.BINANCE,
            )

            if not canonical:
                continue

            instruments[canonical] = {
                "symbol": canonical,
                "exchange_symbol": raw_symbol,
                "status": row.get("status"),
                "contract_type": row.get("contractType"),
                "base_asset": row.get("baseAsset"),
                "quote_asset": row.get("quoteAsset"),
                "margin_asset": row.get("marginAsset"),
                "source_exchange": ExchangeName.BINANCE.value,
            }

        if not instruments:
            self.record_failure()
            return {}

        return instruments

    async def get_tickers(self) -> Dict[str, Any]:
        """Return canonical Binance ticker map.

        24hr ticker supplies volume/last price.
        bookTicker supplies best bid/ask.
        exchangeInfo supplies perpetual/USDT eligibility.
        """
        instruments = await self.get_instruments()

        if not instruments:
            return {}

        ticker_url = f"{BINANCE_BASE}/fapi/v1/ticker/24hr"
        ticker_data = await self._request_with_retry(
            ticker_url,
            {},
            request_weight=TICKER_24H_ALL_WEIGHT,
        )

        if self._error_result(ticker_data):
            return {}

        if not isinstance(ticker_data, list):
            self.record_failure()
            return {}

        book_url = f"{BINANCE_BASE}/fapi/v1/ticker/bookTicker"
        book_data = await self._request_with_retry(
            book_url,
            {},
            request_weight=BOOK_TICKER_ALL_WEIGHT,
        )

        book_map: Dict[str, Dict[str, Any]] = {}

        if isinstance(book_data, list):
            for row in book_data:
                if not isinstance(row, dict):
                    continue

                raw_symbol = row.get("symbol")

                if isinstance(raw_symbol, str):
                    book_map[raw_symbol] = row

        tickers: Dict[str, Any] = {}

        for row in ticker_data:
            if not isinstance(row, dict):
                continue

            raw_symbol = row.get("symbol")

            if not isinstance(raw_symbol, str):
                continue

            canonical = canonical_symbol(
                raw_symbol,
                ExchangeName.BINANCE,
            )

            if not canonical or canonical not in instruments:
                continue

            last_price = _positive_float(row.get("lastPrice"))

            if last_price is None:
                continue

            book = book_map.get(raw_symbol, {})

            close_time = _epoch_seconds(row.get("closeTime"))

            tickers[canonical] = {
                "symbol": canonical,
                "exchange_symbol": raw_symbol,
                "source_exchange": ExchangeName.BINANCE.value,
                "last_price": last_price,
                "quote_volume_usdt_24h": _non_negative_float(
                    row.get("quoteVolume")
                ),
                "volume_24h": _non_negative_float(
                    row.get("volume")
                ),
                "bid_price": _positive_float(
                    book.get("bidPrice")
                ),
                "ask_price": _positive_float(
                    book.get("askPrice")
                ),
                "bid_size": _non_negative_float(
                    book.get("bidQty")
                ),
                "ask_size": _non_negative_float(
                    book.get("askQty")
                ),
                "exchange_timestamp": close_time,
                "contract_type": instruments[canonical].get(
                    "contract_type"
                ),
                "status": instruments[canonical].get("status"),
                "quote_asset": instruments[canonical].get(
                    "quote_asset"
                ),
                "margin_asset": instruments[canonical].get(
                    "margin_asset"
                ),
                "open_interest_usdt": None,
            }

        if not tickers:
            self.record_failure()
            return {}

        return tickers

    async def get_ohlcv(
        self,
        symbol: str,
        timeframe: str,
    ) -> List[Dict[str, Any]]:
        """Return normalized Binance candles in ascending order."""
        interval = BINANCE_TIMEFRAME_MAP.get(timeframe)
        timeframe_seconds = BINANCE_TIMEFRAME_SECONDS.get(timeframe)

        if interval is None or timeframe_seconds is None:
            return []

        canonical = canonical_symbol(
            symbol,
            ExchangeName.BINANCE,
        )

        if not canonical:
            return []

        exchange_symbol = normalize_symbol(
            canonical,
            ExchangeName.BINANCE,
        )

        if not exchange_symbol:
            return []

        url = f"{BINANCE_BASE}/fapi/v1/klines"

        params: Dict[str, Any] = {
            "symbol": exchange_symbol,
            "interval": interval,
            "limit": RAW_KLINE_LIMIT,
        }

        data = await self._request_with_retry(
            url,
            params,
            request_weight=KLINE_WEIGHT,
        )

        if self._error_result(data):
            return []

        if not isinstance(data, list):
            return []

        candles: List[Dict[str, Any]] = []

        for row in data:
            if not isinstance(row, list) or len(row) < 7:
                continue

            open_time = _epoch_seconds(row[0])
            open_price = _positive_float(row[1])
            high = _positive_float(row[2])
            low = _positive_float(row[3])
            close = _positive_float(row[4])
            volume = _non_negative_float(row[5])
            exchange_close_time = _epoch_seconds(row[6])

            if (
                open_time is None
                or open_price is None
                or high is None
                or low is None
                or close is None
                or volume is None
                or exchange_close_time is None
            ):
                continue

            if high < max(open_price, close):
                continue

            if low > min(open_price, close):
                continue

            if high < low:
                continue

            canonical_close_time = (
                open_time + float(timeframe_seconds)
            )

            candles.append(
                {
                    "open_time": open_time,
                    "close_time": canonical_close_time,
                    "exchange_close_time": exchange_close_time,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": volume,
                    "source_exchange": ExchangeName.BINANCE.value,
                    "symbol": canonical,
                    "timeframe": timeframe,
                }
            )

        candles.sort(key=lambda row: row["open_time"])

        return candles

    async def get_open_interest(
        self,
        symbol: str,
    ) -> Dict[str, Any]:
        """Return native OI plus authoritative USDT OI value when available.

        Native OI comes from /fapi/v1/openInterest.
        USDT OI comes only from sumOpenInterestValue in
        /futures/data/openInterestHist.
        """
        canonical = canonical_symbol(
            symbol,
            ExchangeName.BINANCE,
        )

        if not canonical:
            return {}

        exchange_symbol = normalize_symbol(
            canonical,
            ExchangeName.BINANCE,
        )

        if not exchange_symbol:
            return {}

        native_url = f"{BINANCE_BASE}/fapi/v1/openInterest"

        native_data = await self._request_with_retry(
            native_url,
            {"symbol": exchange_symbol},
            request_weight=OPEN_INTEREST_WEIGHT,
        )

        if self._error_result(native_data):
            return {}

        if not isinstance(native_data, dict):
            return {}

        native_oi = _non_negative_float(
            native_data.get("openInterest")
        )
        native_time = _epoch_seconds(
            native_data.get("time")
        )

        if native_oi is None or native_time is None:
            return {}

        hist_url = (
            f"{BINANCE_BASE}/futures/data/openInterestHist"
        )

        hist_data = await self._request_with_retry(
            hist_url,
            {
                "symbol": exchange_symbol,
                "period": "5m",
                "limit": 1,
            },
            request_weight=OPEN_INTEREST_HIST_WEIGHT,
        )

        oi_usdt: Optional[float] = None
        valuation_timestamp: float = native_time

        if isinstance(hist_data, list):
            latest: Optional[Dict[str, Any]] = None
            latest_timestamp = -1.0

            for row in hist_data:
                if not isinstance(row, dict):
                    continue

                timestamp = _epoch_seconds(
                    row.get("timestamp")
                )

                if timestamp is None:
                    continue

                if timestamp > latest_timestamp:
                    latest_timestamp = timestamp
                    latest = row

            if latest is not None:
                oi_usdt = _non_negative_float(
                    latest.get("sumOpenInterestValue")
                )

                if latest_timestamp >= 0:
                    valuation_timestamp = latest_timestamp

        mapped: Dict[str, Any] = {
            "symbol": canonical,
            "exchange_symbol": exchange_symbol,
            "source_exchange": ExchangeName.BINANCE.value,
            "open_interest_native": native_oi,
            "open_interest_usdt": oi_usdt,
            "valuation_timestamp": valuation_timestamp,
        }

        return mapped

    async def get_premium_index(
        self,
        symbol: str,
    ) -> Dict[str, Any]:
        """Return mark/index/funding data for one symbol."""
        canonical = canonical_symbol(
            symbol,
            ExchangeName.BINANCE,
        )

        if not canonical:
            return {}

        exchange_symbol = normalize_symbol(
            canonical,
            ExchangeName.BINANCE,
        )

        url = f"{BINANCE_BASE}/fapi/v1/premiumIndex"

        data = await self._request_with_retry(
            url,
            {"symbol": exchange_symbol},
            request_weight=PREMIUM_INDEX_WEIGHT,
        )

        if self._error_result(data):
            return {}

        if not isinstance(data, dict):
            return {}

        if data.get("symbol") != exchange_symbol:
            return {}

        mark_price = _positive_float(data.get("markPrice"))
        index_price = _positive_float(data.get("indexPrice"))
        funding_rate = _finite_float(data.get("lastFundingRate"))

        if mark_price is None or index_price is None:
            return {}

        return {
            "symbol": canonical,
            "exchange_symbol": exchange_symbol,
            "source_exchange": ExchangeName.BINANCE.value,
            "mark_price": mark_price,
            "index_price": index_price,
            "funding_rate": funding_rate,
            "next_funding_time": _epoch_seconds(
                data.get("nextFundingTime")
            ),
            "exchange_timestamp": _epoch_seconds(
                data.get("time")
            ),
        }

    async def get_server_time(self) -> float:
        """Return Binance server time in epoch seconds."""
        url = f"{BINANCE_BASE}/fapi/v1/time"

        data = await self._request_with_retry(
            url,
            {},
            request_weight=SERVER_TIME_WEIGHT,
        )

        if self._error_result(data):
            return 0.0

        if not isinstance(data, dict):
            return 0.0

        timestamp = _epoch_seconds(data.get("serverTime"))

        if timestamp is None:
            return 0.0

        return timestamp
