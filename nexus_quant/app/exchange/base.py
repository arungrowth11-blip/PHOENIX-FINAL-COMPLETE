from __future__ import annotations

import asyncio
import random
import time
from abc import ABC, abstractmethod
from typing import Any

from decimal import Decimal
from app.derivatives.models import FundingEvent, FundingSnapshot, InstrumentSpec, MaintenanceTier
from urllib.parse import urljoin

import aiohttp

from app.market_data.models import Candle, Market
from app.market_data.validation import DataValidationError, TIMEFRAME_MS, validate_candles, validate_market


class ExchangeError(RuntimeError):
    pass


class PublicExchange(ABC):
    name: str
    supported_timeframes = TIMEFRAME_MS

    def __init__(self, base_url: str, timeout_seconds: int = 12, concurrency: int = 5,
                 max_retries: int = 2):
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds, connect=min(timeout_seconds, 5))
        self.semaphore = asyncio.Semaphore(concurrency)
        self.max_retries = max_retries
        self.session: aiohttp.ClientSession | None = None

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(
            timeout=self.timeout,
            headers={"User-Agent": "NexusQuant/0.2.2 (public-market-data; read-only)",
                     "Accept": "application/json"},
        )
        return self

    async def __aexit__(self, *_: object):
        if self.session and not self.session.closed:
            await self.session.close()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self.session:
            raise ExchangeError(f"{self.name}: adapter session is not open")
        url = urljoin(self.base_url, path.lstrip("/"))
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with self.semaphore:
                    async with self.session.get(url, params=params) as response:
                        if response.status == 429:
                            retry_after = response.headers.get("Retry-After", "1")
                            try:
                                delay = min(max(float(retry_after), 0.25), 8.0)
                            except ValueError:
                                delay = 1.0
                            raise _RateLimit(delay)
                        if response.status in {418, 403, 451}:
                            body = (await response.text())[:240]
                            raise ExchangeError(f"{self.name}: access blocked (HTTP {response.status}): {body}")
                        if response.status >= 500:
                            raise ExchangeError(f"{self.name}: exchange server error HTTP {response.status}")
                        if response.status != 200:
                            body = (await response.text())[:240]
                            raise ExchangeError(f"{self.name}: HTTP {response.status}: {body}")
                        try:
                            payload = await response.json(content_type=None)
                        except Exception as exc:
                            raise ExchangeError(f"{self.name}: invalid JSON response") from exc
                        return self._check_payload(payload)
            except _RateLimit as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                await asyncio.sleep(exc.delay)
            except (aiohttp.ClientError, asyncio.TimeoutError, ExchangeError) as exc:
                last_error = exc
                if attempt >= self.max_retries or (isinstance(exc, ExchangeError) and "blocked" in str(exc)):
                    break
                await asyncio.sleep(min(0.35 * (2 ** attempt) + random.random() * 0.15, 2.0))
        raise ExchangeError(f"{self.name}: {last_error}") from last_error

    def _check_payload(self, payload: Any) -> Any:
        if not isinstance(payload, dict):
            return payload
        # Exchange-specific checks are overridden where necessary.
        return payload

    @abstractmethod
    async def server_time_ms(self) -> int: ...

    @abstractmethod
    async def market_universe(self) -> list[Market]: ...

    @abstractmethod
    async def candles(self, market: Market, timeframe: str, limit: int, now_ms: int) -> list[Candle]: ...

    async def one_ticker(self, market: Market) -> dict[str, float | None]:
        return {"last": market.last_price, "bid": market.bid, "ask": market.ask}

    async def contract_spec(self, market: Market) -> InstrumentSpec:
        raise ExchangeError(f"{self.name}: contract specification endpoint is not implemented")

    async def maintenance_tiers(self, market: Market, spec: InstrumentSpec) -> list[MaintenanceTier]:
        raise ExchangeError(f"{self.name}: verified maintenance tiers are unavailable")

    async def funding_snapshot(self, market: Market) -> FundingSnapshot:
        raise ExchangeError(f"{self.name}: funding snapshot endpoint is not implemented")

    async def funding_history(self, market: Market, *, start_ms: int, end_ms: int) -> list[FundingEvent]:
        raise ExchangeError(f"{self.name}: historical funding endpoint is not implemented")

    async def mark_price_at(self, market: Market, timestamp_ms: int) -> Decimal:
        raise ExchangeError(f"{self.name}: historical mark price at funding time is unavailable")

    async def historical_candles(self, market: Market, timeframe: str, *,
                                 start_ms: int, end_ms: int) -> list[Candle]:
        raise ExchangeError(f"{self.name}: historical candle range is not implemented")

    async def historical_mark_candles(self, market: Market, timeframe: str, *,
                                      start_ms: int, end_ms: int) -> list[Candle]:
        raise ExchangeError(f"{self.name}: historical mark-price candles are not implemented")


    @staticmethod
    def validate_series(rows: list[Candle], timeframe: str, now_ms: int, min_bars: int = 55) -> list[Candle]:
        try:
            return validate_candles(rows, timeframe, now_ms, min_bars=min_bars)
        except DataValidationError as exc:
            raise ExchangeError(str(exc)) from exc


class _RateLimit(Exception):
    def __init__(self, delay: float):
        self.delay = delay
        super().__init__(f"rate limited; retry in {delay}s")
