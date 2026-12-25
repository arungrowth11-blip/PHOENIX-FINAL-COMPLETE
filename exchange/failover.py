# exchange/failover.py — 3-exchange priority / failover logic
# ---------------------------------------------------------------------------
# Priority: Bybit > Binance > OKX
#
# Only final exhausted failures affect an exchange's failure counter.
# RATE_LIMITED is separate and must never trigger cooldown.
#
# Three final consecutive failures -> 300 second cooldown.
# Success resets only the successful exchange.
# If all exchanges are cooling/unavailable -> DATA_UNAVAILABLE.

from __future__ import annotations

from typing import Dict, List, Tuple, Union

from core.outcomes import Outcome
from exchange import ExchangeName
from exchange.adapter import BaseAdapter
from exchange.binance import BinanceAdapter
from exchange.bybit import BybitAdapter
from exchange.okx import OkxAdapter
from exchange.rate_limiter import RateLimiter, get_rate_limiter


EXCHANGE_PRIORITY: List[ExchangeName] = [
    ExchangeName.BYBIT,
    ExchangeName.BINANCE,
    ExchangeName.OKX,
]

COOLDOWN_SECONDS: float = 300.0

ExchangeSelection = Union[Tuple[ExchangeName, BaseAdapter], Outcome]


class FailoverManager:
    """Manage deterministic failover across the supported exchanges."""

    def __init__(self) -> None:
        self.adapters: Dict[ExchangeName, BaseAdapter] = {
            ExchangeName.BYBIT: BybitAdapter(),
            ExchangeName.BINANCE: BinanceAdapter(),
            ExchangeName.OKX: OkxAdapter(),
        }

        for adapter in self.adapters.values():
            adapter.set_rate_limiter(get_rate_limiter(adapter.name))

    def set_rate_limiters(
        self,
        limiters: Dict[ExchangeName, RateLimiter],
    ) -> None:
        """Inject independent per-exchange rate limiters."""
        for name, limiter in limiters.items():
            adapter = self.adapters.get(name)

            if adapter is not None:
                adapter.set_rate_limiter(limiter)

    def _get_available_exchanges(
        self,
    ) -> List[Tuple[ExchangeName, BaseAdapter]]:
        """Return exchanges that are currently outside cooldown."""
        available: List[Tuple[ExchangeName, BaseAdapter]] = []

        for name in EXCHANGE_PRIORITY:
            adapter = self.adapters[name]

            if adapter.can_request():
                available.append((name, adapter))

        return available

    def select_exchange(self) -> ExchangeSelection:
        """Select the highest-priority available exchange.

        Returns Outcome.DATA_UNAVAILABLE when none are available.
        """
        available = self._get_available_exchanges()

        if not available:
            return Outcome.DATA_UNAVAILABLE

        return available[0]

    def record_success(self, exchange_name: ExchangeName) -> None:
        """Reset only the selected exchange's failure state."""
        adapter = self.adapters.get(exchange_name)

        if adapter is not None:
            adapter.record_success()

    def record_failure(self, exchange_name: ExchangeName) -> None:
        """Record one final exhausted failure for one exchange."""
        adapter = self.adapters.get(exchange_name)

        if adapter is not None:
            adapter.record_failure()

    def should_degrade(self) -> bool:
        """Return True when no exchange is currently available."""
        return not self._get_available_exchanges()
