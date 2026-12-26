from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any


def D(value: Any, field: str) -> Decimal:
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{field} must be a decimal number") from exc
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    return result


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    exchange: str
    exchange_symbol: str
    canonical_symbol: str
    contract_type: str                 # only "linear" is supported in v0.3
    settle_currency: str
    base_units_per_contract: Decimal   # e.g. OKX BTC-USDT-SWAP ctVal in BTC
    price_tick: Decimal
    quantity_step: Decimal             # exchange order quantity is expressed in contracts
    minimum_quantity: Decimal
    minimum_notional: Decimal
    maximum_quantity: Decimal | None
    maximum_leverage: Decimal | None
    funding_interval_minutes: int | None
    source_timestamp_ms: int
    source: str = "EXCHANGE_PUBLIC_INSTRUMENTS"

    def __post_init__(self):
        positive = (
            ("base_units_per_contract", self.base_units_per_contract),
            ("price_tick", self.price_tick),
            ("quantity_step", self.quantity_step),
            ("minimum_quantity", self.minimum_quantity),
        )
        for name, value in positive:
            if D(value, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if D(self.minimum_notional, "minimum_notional") < 0:
            raise ValueError("minimum_notional cannot be negative")
        if self.maximum_quantity is not None and D(self.maximum_quantity, "maximum_quantity") <= 0:
            raise ValueError("maximum_quantity must be positive")
        if self.contract_type != "linear" or self.settle_currency != "USDT":
            raise ValueError("only USDT-settled linear contracts are supported")
        if self.source_timestamp_ms <= 0:
            raise ValueError("instrument source timestamp is required")

    def to_dict(self) -> dict[str, Any]:
        return {key: (str(value) if isinstance(value, Decimal) else value)
                for key, value in asdict(self).items()}


@dataclass(frozen=True, slots=True)
class MaintenanceTier:
    exchange: str
    exchange_symbol: str
    tier_id: str
    maximum_notional: Decimal
    maintenance_rate: Decimal
    maintenance_deduction: Decimal
    maximum_leverage: Decimal
    source_timestamp_ms: int
    source: str
    maximum_contracts: Decimal | None = None

    def __post_init__(self):
        if self.maximum_contracts is not None and D(self.maximum_contracts, "maximum_contracts") <= 0:
            raise ValueError("maximum_contracts must be positive")
        if D(self.maximum_notional, "maximum_notional") <= 0:
            raise ValueError("tier maximum_notional must be positive")
        if not (Decimal("0") < D(self.maintenance_rate, "maintenance_rate") < Decimal("1")):
            raise ValueError("maintenance_rate must be between zero and one")
        if D(self.maintenance_deduction, "maintenance_deduction") < 0:
            raise ValueError("maintenance_deduction cannot be negative")
        if D(self.maximum_leverage, "maximum_leverage") < 1:
            raise ValueError("maximum_leverage must be at least one")
        if self.source_timestamp_ms <= 0:
            raise ValueError("tier source timestamp is required")


@dataclass(frozen=True, slots=True)
class FundingSnapshot:
    exchange: str
    exchange_symbol: str
    funding_rate: Decimal
    funding_time_ms: int
    next_funding_time_ms: int | None
    mark_price: Decimal
    source_timestamp_ms: int
    source: str

    def __post_init__(self):
        if D(self.mark_price, "mark_price") <= 0:
            raise ValueError("mark price must be positive")
        if self.funding_time_ms <= 0 or self.source_timestamp_ms <= 0:
            raise ValueError("funding and source timestamps are required")


@dataclass(frozen=True, slots=True)
class FundingEvent:
    exchange: str
    exchange_symbol: str
    funding_time_ms: int
    funding_rate: Decimal
    mark_price: Decimal | None = None
    source: str = "EXCHANGE_FUNDING_HISTORY"
