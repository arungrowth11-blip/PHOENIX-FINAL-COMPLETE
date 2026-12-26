from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_CEILING, ROUND_FLOOR
from typing import Iterable

from app.derivatives.models import D, FundingEvent, InstrumentSpec, MaintenanceTier


class DerivativeAccountingError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class LinearPosition:
    exchange: str
    exchange_symbol: str
    side: str
    contracts: Decimal
    entry_price: Decimal
    leverage: Decimal
    initial_margin: Decimal
    entry_fee: Decimal
    funding_cashflow: Decimal
    maintenance_rate: Decimal
    maintenance_deduction: Decimal
    liquidation_price: Decimal | None


def _side_sign(side: str) -> Decimal:
    if side == "LONG":
        return Decimal("1")
    if side == "SHORT":
        return Decimal("-1")
    raise DerivativeAccountingError("side must be LONG or SHORT")


def floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    value, step = D(value, "value"), D(step, "step")
    if step <= 0:
        raise DerivativeAccountingError("step must be positive")
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def round_price(value: Decimal, tick: Decimal, *, direction: str) -> Decimal:
    value, tick = D(value, "price"), D(tick, "tick")
    if value <= 0 or tick <= 0:
        raise DerivativeAccountingError("price and tick must be positive")
    if direction == "down":
        mode = ROUND_FLOOR
    elif direction == "up":
        mode = ROUND_CEILING
    else:
        raise DerivativeAccountingError("direction must be down or up")
    return (value / tick).to_integral_value(rounding=mode) * tick


def contract_notional(spec: InstrumentSpec, contracts: Decimal, price: Decimal) -> Decimal:
    qty, px = D(contracts, "contracts"), D(price, "price")
    if qty <= 0 or px <= 0:
        raise DerivativeAccountingError("contracts and price must be positive")
    return qty * D(spec.base_units_per_contract, "base_units_per_contract") * px


def contracts_for_notional(spec: InstrumentSpec, notional: Decimal, price: Decimal) -> Decimal:
    target, px = D(notional, "notional"), D(price, "price")
    if target <= 0 or px <= 0:
        raise DerivativeAccountingError("notional and price must be positive")
    raw = target / (D(spec.base_units_per_contract, "base_units_per_contract") * px)
    result = floor_to_step(raw, D(spec.quantity_step, "quantity_step"))
    if result < D(spec.minimum_quantity, "minimum_quantity"):
        raise DerivativeAccountingError("position is below the exchange minimum quantity")
    if result * D(spec.base_units_per_contract, "base_units_per_contract") * px < D(spec.minimum_notional, "minimum_notional"):
        raise DerivativeAccountingError("position is below the exchange minimum notional")
    if spec.maximum_quantity is not None and result > D(spec.maximum_quantity, "maximum_quantity"):
        raise DerivativeAccountingError("position exceeds exchange maximum quantity")
    return result


def tier_for_notional(tiers: Iterable[MaintenanceTier], notional: Decimal,
                      contracts: Decimal | None = None) -> MaintenanceTier:
    target = D(notional, "notional")
    ordered = sorted(tiers, key=lambda item: item.maximum_notional)
    has_contract_limits = all(item.maximum_contracts is not None for item in ordered)
    for tier in ordered:
        boundary = D(tier.maximum_contracts, "maximum_contracts") if has_contract_limits else D(tier.maximum_notional, "maximum_notional")
        value = D(contracts, "contracts") if has_contract_limits and contracts is not None else target
        if value <= boundary:
            return tier
    raise DerivativeAccountingError("position exceeds the highest verified maintenance-margin tier")


def funding_cashflow(*, side: str, spec: InstrumentSpec, contracts: Decimal,
                     mark_price: Decimal, funding_rate: Decimal) -> Decimal:
    """Positive funding rate means longs pay shorts; result is signed account cashflow."""
    sign = _side_sign(side)
    notional = contract_notional(spec, contracts, mark_price)
    rate = D(funding_rate, "funding_rate")
    if abs(rate) > Decimal("0.05"):
        raise DerivativeAccountingError("funding rate outside hard safety bound of +/-5%")
    return -sign * notional * rate


def liquidation_price(*, side: str, spec: InstrumentSpec, contracts: Decimal,
                      entry_price: Decimal, initial_margin: Decimal,
                      maintenance_rate: Decimal, maintenance_deduction: Decimal = Decimal("0"),
                      accrued_funding: Decimal = Decimal("0"),
                      estimated_exit_fee_rate: Decimal = Decimal("0")) -> Decimal:
    """Isolated linear-perpetual liquidation estimate in quote currency.

    Equity includes initial margin, unrealised PnL, funding cashflow and the
    estimated close fee. Cross-margin, portfolio offsets, insurance-fund
    handling and exchange-specific liquidation tiers beyond the supplied
    schedule are intentionally not approximated.
    """
    sign = _side_sign(side)
    qty = D(contracts, "contracts") * D(spec.base_units_per_contract, "base_units_per_contract")
    entry = D(entry_price, "entry_price")
    margin = D(initial_margin, "initial_margin")
    mmr = D(maintenance_rate, "maintenance_rate")
    deduction = D(maintenance_deduction, "maintenance_deduction")
    funding = D(accrued_funding, "accrued_funding")
    fee_rate = D(estimated_exit_fee_rate, "estimated_exit_fee_rate")
    if qty <= 0 or entry <= 0 or margin <= 0:
        raise DerivativeAccountingError("contracts, entry price and initial margin must be positive")
    if not (Decimal("0") < mmr < Decimal("1")):
        raise DerivativeAccountingError("maintenance rate must be between zero and one")
    if deduction < 0 or fee_rate < 0 or fee_rate >= Decimal("0.5"):
        raise DerivativeAccountingError("invalid maintenance deduction or exit fee")
    # Solve: margin + signed Q*(P-entry) + funding - Q*P*fee = Q*P*MMR - deduction.
    if side == "LONG":
        denominator = qty * (Decimal("1") - fee_rate - mmr)
        numerator = qty * entry - margin - funding - deduction
    else:
        denominator = qty * (Decimal("1") + fee_rate + mmr)
        numerator = margin + qty * entry + funding + deduction
    if denominator <= 0:
        raise DerivativeAccountingError("liquidation denominator is not positive")
    result = numerator / denominator
    if result <= 0:
        raise DerivativeAccountingError("computed liquidation price is non-positive; reject position sizing")
    return result


def build_isolated_position(*, spec: InstrumentSpec, tiers: Iterable[MaintenanceTier],
                            side: str, contracts: Decimal, entry_price: Decimal,
                            leverage: Decimal, fee_rate: Decimal,
                            funding_cashflow_accrued: Decimal = Decimal("0")) -> LinearPosition:
    sign = _side_sign(side)
    qty = D(contracts, "contracts")
    price = D(entry_price, "entry_price")
    lev = D(leverage, "leverage")
    fees = D(fee_rate, "fee_rate")
    if qty <= 0 or qty != floor_to_step(qty, D(spec.quantity_step, "quantity_step")):
        raise DerivativeAccountingError("contract quantity is not a positive multiple of exchange quantity step")
    if qty < D(spec.minimum_quantity, "minimum_quantity"):
        raise DerivativeAccountingError("contract quantity is below exchange minimum")
    if price <= 0 or price != round_price(price, D(spec.price_tick, "price_tick"), direction="down"):
        raise DerivativeAccountingError("entry price is not aligned to the exchange tick")
    if lev < 1 or fees < 0 or fees >= Decimal("0.5"):
        raise DerivativeAccountingError("invalid leverage or fee rate")
    notional = contract_notional(spec, qty, price)
    if notional < D(spec.minimum_notional, "minimum_notional"):
        raise DerivativeAccountingError("notional is below exchange minimum")
    tier = tier_for_notional(tiers, notional, qty)
    if lev > min(D(tier.maximum_leverage, "maximum_leverage"),
                 D(spec.maximum_leverage or tier.maximum_leverage, "instrument maximum leverage")):
        raise DerivativeAccountingError("requested leverage exceeds verified exchange tier/instrument limit")
    margin = notional / lev
    entry_fee = notional * fees
    try:
        liq = liquidation_price(side=side, spec=spec, contracts=qty, entry_price=price,
                                initial_margin=margin, maintenance_rate=tier.maintenance_rate,
                                maintenance_deduction=tier.maintenance_deduction,
                                accrued_funding=D(funding_cashflow_accrued, "funding_cashflow_accrued"),
                                estimated_exit_fee_rate=fees)
    except DerivativeAccountingError as exc:
        # At 1x isolated margin a long may have no positive-price liquidation
        # threshold; persist NULL rather than invent a positive liquidation price.
        if "non-positive" not in str(exc):
            raise
        liq = None
    return LinearPosition(spec.exchange, spec.exchange_symbol, side, qty, price, lev, margin,
                          entry_fee, D(funding_cashflow_accrued, "funding_cashflow_accrued"),
                          tier.maintenance_rate, tier.maintenance_deduction, liq)


def apply_funding_events(*, side: str, spec: InstrumentSpec, contracts: Decimal,
                         events: Iterable[FundingEvent], after_ms: int, through_ms: int) -> tuple[Decimal, list[FundingEvent]]:
    if through_ms < after_ms:
        raise DerivativeAccountingError("funding event range is reversed")
    accepted = sorted((event for event in events
                       if event.exchange == spec.exchange and event.exchange_symbol == spec.exchange_symbol
                       and after_ms < event.funding_time_ms <= through_ms),
                      key=lambda event: event.funding_time_ms)
    seen: set[int] = set()
    total = Decimal("0")
    unique: list[FundingEvent] = []
    for event in accepted:
        if event.funding_time_ms in seen:
            continue
        seen.add(event.funding_time_ms)
        if event.mark_price is None:
            raise DerivativeAccountingError("historical funding event has no mark price; exact cashflow cannot be calculated")
        total += funding_cashflow(side=side, spec=spec, contracts=contracts,
                                  mark_price=event.mark_price, funding_rate=event.funding_rate)
        unique.append(event)
    return total, unique
