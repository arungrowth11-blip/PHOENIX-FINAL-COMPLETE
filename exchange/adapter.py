# exchange/adapter.py — Base exchange adapter contract
# ---------------------------------------------------------------------------
# Fail-closed:
# missing/unreliable exchange data -> UNKNOWN/unavailable.
#
# Supports both JSON objects and JSON arrays because exchange public
# market-data endpoints legitimately return either shape.

from __future__ import annotations

import abc
import asyncio
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

import aiohttp

from exchange import ExchangeName, ExchangeStatus

__all__ = ["BaseAdapter", "ExchangeName", "ExchangeStatus"]

if TYPE_CHECKING:
    from exchange.rate_limiter import RateLimiter


JsonPayload = Union[Dict[str, Any], List[Any]]


class BaseAdapter(abc.ABC):
    """Abstract base class shared by all exchange adapters."""

    HTTP_TIMEOUT_SECONDS: float = 30.0
    FAILURE_COOLDOWN_SECONDS: float = 300.0
    MAX_CONSECUTIVE_FAILURES: int = 3

    def __init__(self, name: ExchangeName) -> None:
        self.name: ExchangeName = name
        self.consecutive_final_failures: int = 0
        self.cooldown_until: float = 0.0
        self._rate_limiter: Optional["RateLimiter"] = None

    def set_rate_limiter(self, limiter: "RateLimiter") -> None:
        """Inject this exchange's independent rate limiter."""
        self._rate_limiter = limiter

    def _check_rate_limit(self, weight: int = 1) -> bool:
        """Reserve request weight before the HTTP request."""
        limiter = self._rate_limiter

        if limiter is None:
            return True

        return bool(limiter.try_consume(weight))

    def can_request(self) -> bool:
        """Return True when this exchange is outside cooldown."""
        return time.time() >= self.cooldown_until

    def record_success(self) -> None:
        """Reset this exchange's failure state."""
        self.consecutive_final_failures = 0
        self.cooldown_until = 0.0

    def record_failure(self) -> None:
        """Record one final exhausted exchange failure."""
        self.consecutive_final_failures += 1

        if self.consecutive_final_failures >= self.MAX_CONSECUTIVE_FAILURES:
            self.cooldown_until = (
                time.time() + self.FAILURE_COOLDOWN_SECONDS
            )

    async def _get_json(
        self,
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Optional[JsonPayload]:
        """GET one JSON object/array with rate-limit protection."""
        if not self.can_request():
            return {"_cooldown": True}

        if not self._check_rate_limit(request_weight):
            return {"_rate_limited": True}

        timeout = aiohttp.ClientTimeout(
            total=self.HTTP_TIMEOUT_SECONDS
        )

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    params=params,
                    timeout=timeout,
                ) as response:
                    if response.status != 200:
                        body = await response.text()
                        return {
                            "error": f"http_{response.status}",
                            "body": body,
                        }

                    payload = await response.json()

                    if isinstance(payload, dict):
                        return {
                            str(key): value
                            for key, value in payload.items()
                        }

                    if isinstance(payload, list):
                        return list(payload)

                    return {"error": "invalid_json_payload"}

        except asyncio.TimeoutError:
            return {"error": "timeout"}
        except aiohttp.ClientError as exc:
            return {"error": f"client_error:{exc}"}
        except Exception as exc:
            return {"error": f"unexpected_error:{exc}"}

    async def _get(
        self,
        url: str,
        params: Dict[str, Any],
        request_weight: int = 1,
    ) -> Optional[Dict[str, Any]]:
        """GET helper for endpoints expected to return an object."""
        payload = await self._get_json(
            url,
            params,
            request_weight=request_weight,
        )

        if payload is None:
            return None

        if isinstance(payload, list):
            return {"error": "invalid_json_object"}

        return payload

    @abc.abstractmethod
    async def get_tickers(self) -> Dict[str, Any]:
        """Return canonical ticker data."""

    @abc.abstractmethod
    async def get_ohlcv(
        self,
        symbol: str,
        timeframe: str,
    ) -> List[Dict[str, Any]]:
        """Return canonical/raw OHLCV data."""

    @abc.abstractmethod
    async def get_open_interest(
        self,
        symbol: str,
    ) -> Dict[str, Any]:
        """Return open-interest data."""

    @abc.abstractmethod
    async def get_server_time(self) -> float:
        """Return server time in UTC epoch seconds."""

    def wrap_ticker(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize ticker response."""
        return raw

    def wrap_ohlcv(
        self,
        raw: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Normalize OHLCV response."""
        return raw

    def wrap_open_interest(
        self,
        raw: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Normalize OI response."""
        return raw

    def wrap_server_time(self, raw: float) -> float:
        """Normalize server time."""
        return float(raw)
