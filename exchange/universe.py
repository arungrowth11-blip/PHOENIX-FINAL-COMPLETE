# exchange/universe.py — PHOENIX canonical universe ranking
# ---------------------------------------------------------------------------
# Purpose:
#   Build a deterministic top-N universe from already-normalized exchange
#   market data.
#
# Eligibility:
#   status              == TRADING
#   quote asset         == USDT
#   contract type       == PERPETUAL
#   24h quote volume    >= 50,000,000 USDT
#   OI in USDT          >= 10,000,000
#
# Ranking:
#   volume percentile   = (N - rank) / (N - 1)
#   OI percentile       = (N - rank) / (N - 1)
#   score               = 0.60 * volume + 0.40 * OI
#
# Tie policy:
#   Equal metric values receive the average rank.
#
# Determinism:
#   Equal final scores are ordered lexicographically by canonical symbol.
#
# Caching:
#   Universe TTL = 4 hours.
#   Universe cache is independent of ticker TTL.
#   Ticker expiry must never itself rebuild this universe.
#
# Fail-closed:
#   Missing, non-finite, negative or malformed ranking inputs are excluded.
#   An empty eligible set produces an empty universe.
#
# IMPORTANT:
#   No conversion/inference is performed for volume or OI units here.
#   Upstream exchange adapters must supply authoritative canonical fields.

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Mapping, Optional


from exchange import ExchangeName
from exchange.symbol import canonical_symbol


__all__ = [
    "VOLUME_THRESHOLD",
    "OI_THRESHOLD",
    "UNIVERSE_REFRESH_INTERVAL",
    "UNIVERSE_SIZE",
    "VOLUME_WEIGHT",
    "OI_WEIGHT",
    "UniverseResult",
    "ExchangeUniverse",
]


VOLUME_THRESHOLD: float = 50_000_000.0
OI_THRESHOLD: float = 10_000_000.0

UNIVERSE_REFRESH_INTERVAL: int = 4 * 3600
UNIVERSE_SIZE: int = 25

VOLUME_WEIGHT: float = 0.60
OI_WEIGHT: float = 0.40


def _normalized_text(value: Any) -> str:
    """Normalize a canonical string field."""
    if not isinstance(value, str):
        return ""
    return value.strip().upper()


def _valid_non_negative_number(value: Any) -> bool:
    """Return True only for finite non-negative numeric values."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False

    return math.isfinite(number) and number >= 0.0


class UniverseResult:
    """Cached result of one universe refresh."""

    def __init__(
        self,
        exchange: ExchangeName,
        symbols: List[str],
        refreshed_at: float,
        ttl_seconds: int = UNIVERSE_REFRESH_INTERVAL,
        *,
        monotonic_refreshed_at: Optional[float] = None,
    ) -> None:
        self.exchange: ExchangeName = exchange
        self.symbols: List[str] = list(symbols)
        self.refreshed_at: float = float(refreshed_at)
        self.ttl_seconds: int = int(ttl_seconds)
        self._monotonic_refreshed_at: float = (
            time.monotonic()
            if monotonic_refreshed_at is None
            else float(monotonic_refreshed_at)
        )

    @property
    def stale(self) -> bool:
        """Return True when the monotonic TTL has expired."""
        return (
            time.monotonic() - self._monotonic_refreshed_at
        ) >= self.ttl_seconds

    def is_fresh(self) -> bool:
        """Return True while the universe remains inside its TTL."""
        return not self.stale


class ExchangeUniverse:
    """Deterministic top-N universe engine for one exchange."""

    def __init__(
        self,
        exchange: ExchangeName,
        *,
        ttl_seconds: int = UNIVERSE_REFRESH_INTERVAL,
        universe_size: int = UNIVERSE_SIZE,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")

        if universe_size <= 0:
            raise ValueError("universe_size must be positive")

        self.exchange: ExchangeName = exchange
        self._ttl: int = int(ttl_seconds)
        self._universe_size: int = int(universe_size)

        self._last_refreshed_epoch: float = 0.0
        self._last_refreshed_monotonic: float = 0.0
        self._symbols: List[str] = []

    @staticmethod
    def _metric_value(
        data: Mapping[str, Any],
        field: str,
    ) -> Optional[float]:
        """Return a finite non-negative metric value or None."""
        value = data.get(field)

        if value is None:
            return None

        if value is None:
            return None

        if not _valid_non_negative_number(value):
            return None

        return float(value)

    def _is_eligible(
        self,
        canonical_status: Any,
        canonical_quote_asset: Any,
        canonical_contract_type: Any,
        quote_volume_usdt_24h: Any,
        open_interest_usdt: Any,
    ) -> bool:
        """Apply the complete fail-closed eligibility gate."""
        status = _normalized_text(canonical_status)
        quote_asset = _normalized_text(canonical_quote_asset)
        contract_type = _normalized_text(canonical_contract_type)

        if status != "TRADING":
            return False

        if quote_asset != "USDT":
            return False

        if contract_type != "PERPETUAL":
            return False

        volume = self._metric_value(
            {"value": quote_volume_usdt_24h},
            "value",
        )
        oi = self._metric_value(
            {"value": open_interest_usdt},
            "value",
        )

        if volume is None or oi is None:
            return False

        if volume < VOLUME_THRESHOLD:
            return False

        if oi < OI_THRESHOLD:
            return False

        return True

    @staticmethod
    def _average_ranks(
        symbols_data: Mapping[str, Mapping[str, Any]],
        field: str,
    ) -> Dict[str, float]:
        """
        Rank a metric descending with average ranks for ties.

        Example:
            values 100, 90, 90, 50
            ranks  1,   2.5,2.5,4
        """
        ordered = sorted(
            symbols_data.items(),
            key=lambda item: (
                -float(item[1][field]),
                item[0],
            ),
        )

        ranks: Dict[str, float] = {}
        n = len(ordered)

        index = 0

        while index < n:
            value = float(ordered[index][1][field])
            end = index + 1

            while (
                end < n
                and float(ordered[end][1][field]) == value
            ):
                end += 1

            # Positions are 1-based:
            # index+1 ... end
            average_rank = (
                (index + 1) + end
            ) / 2.0

            for position in range(index, end):
                ranks[ordered[position][0]] = average_rank

            index = end

        return ranks

    @staticmethod
    def _percentile_score(
        rank: float,
        n: int,
    ) -> float:
        """
        Convert a 1-based rank into the specification percentile.

        N == 1 -> 1.0
        Otherwise -> (N - rank) / (N - 1)
        """
        if n <= 0:
            return 0.0

        if n == 1:
            return 1.0

        if not math.isfinite(rank):
            return 0.0

        if rank < 1.0 or rank > float(n):
            return 0.0

        return (float(n) - rank) / float(n - 1)

    def rank_symbols(
        self,
        symbols_data: Dict[str, Dict[str, Any]],
    ) -> List[str]:
        """
        Rank an already-eligible normalized symbol set.

        Required fields:
            quote_volume_usdt_24h
            open_interest_usdt
        """
        if not symbols_data:
            return []

        safe_data: Dict[str, Dict[str, Any]] = {}

        for symbol, data in symbols_data.items():
            if not isinstance(symbol, str) or not symbol.strip():
                continue

            if not isinstance(data, Mapping):
                continue

            volume = self._metric_value(
                data,
                "quote_volume_usdt_24h",
            )
            oi = self._metric_value(
                data,
                "open_interest_usdt",
            )

            if volume is None or oi is None:
                continue

            safe_data[symbol.strip()] = {
                "quote_volume_usdt_24h": volume,
                "open_interest_usdt": oi,
            }

        if not safe_data:
            return []

        n = len(safe_data)

        volume_ranks = self._average_ranks(
            safe_data,
            "quote_volume_usdt_24h",
        )

        oi_ranks = self._average_ranks(
            safe_data,
            "open_interest_usdt",
        )

        scored: List[tuple[float, str]] = []

        for symbol in safe_data:
            volume_percentile = self._percentile_score(
                volume_ranks[symbol],
                n,
            )

            oi_percentile = self._percentile_score(
                oi_ranks[symbol],
                n,
            )

            rank_score = (
                VOLUME_WEIGHT * volume_percentile
                + OI_WEIGHT * oi_percentile
            )

            if not math.isfinite(rank_score):
                continue

            scored.append((rank_score, symbol))

        # Deterministic:
        # 1. highest score first
        # 2. canonical symbol ascending for exact-score ties
        scored.sort(
            key=lambda item: (-item[0], item[1])
        )

        return [
            symbol
            for _, symbol in scored[: self._universe_size]
        ]

    def _cached_result(self) -> UniverseResult:
        """Build a result object from the current cached universe."""
        return UniverseResult(
            exchange=self.exchange,
            symbols=self._symbols,
            refreshed_at=self._last_refreshed_epoch,
            ttl_seconds=self._ttl,
            monotonic_refreshed_at=(
                self._last_refreshed_monotonic
            ),
        )

    def get_universe(
        self,
        symbols_data: Dict[str, Dict[str, Any]],
    ) -> UniverseResult:
        """
        Return the current universe or perform a 4-hour refresh.

        Important cache rule:
            While the universe TTL is valid, new ticker input does not
            rebuild the universe.

        Refresh behavior:
            Only data supplied at refresh time is considered.
            Invalid/ineligible data is excluded.
            No eligible symbols -> empty universe.
        """
        now_epoch = time.time()
        now_monotonic = time.monotonic()

        if (
            self._last_refreshed_monotonic > 0.0
            and (
                now_monotonic
                - self._last_refreshed_monotonic
            ) < self._ttl
        ):
            return self._cached_result()

        eligible: Dict[str, Dict[str, Any]] = {}

        for raw_symbol, raw_data in symbols_data.items():
            if not isinstance(raw_symbol, str):
                continue

            if not isinstance(raw_data, Mapping):
                continue

            try:
                canonical = canonical_symbol(
                    raw_symbol,
                    self.exchange,
                )
            except (KeyError, ValueError):
                continue

            if not canonical:
                continue

            if not self._is_eligible(
                raw_data.get("canonical_status"),
                raw_data.get("canonical_quote_asset"),
                raw_data.get("canonical_contract_type"),
                raw_data.get("quote_volume_usdt_24h"),
                raw_data.get("open_interest_usdt"),
            ):
                continue

            volume = self._metric_value(
                raw_data,
                "quote_volume_usdt_24h",
            )
            oi = self._metric_value(
                raw_data,
                "open_interest_usdt",
            )

            if volume is None or oi is None:
                continue

            # Store only the fields needed by the ranking layer.
            # This also prevents later mutation of caller-owned dictionaries
            # from changing the current scoring inputs.
            eligible[canonical] = {
                "quote_volume_usdt_24h": volume,
                "open_interest_usdt": oi,
            }

        top_symbols = self.rank_symbols(eligible)

        self._symbols = list(top_symbols)
        self._last_refreshed_epoch = now_epoch
        self._last_refreshed_monotonic = now_monotonic

        return self._cached_result()
