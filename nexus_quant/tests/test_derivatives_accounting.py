from decimal import Decimal as D

import pytest

from app.derivatives.accounting import (
    DerivativeAccountingError, apply_funding_events, build_isolated_position,
    contract_notional, contracts_for_notional, floor_to_step, funding_cashflow,
    liquidation_price, round_price, tier_for_notional,
)
from app.derivatives.models import FundingEvent, InstrumentSpec, MaintenanceTier


def spec(multiplier="0.01", step="1", minimum="1", tick="0.1"):
    return InstrumentSpec("OKX_LINEAR_SWAP", "BTC-USDT-SWAP", "BTCUSDT", "linear", "USDT",
                          D(multiplier), D(tick), D(step), D(minimum), D("5"),
                          None, D("50"), 480, 1_800_000_000_000)


def tiers():
    return [
        MaintenanceTier("OKX_LINEAR_SWAP", "BTC-USDT-SWAP", "1",
                        D("250000"), D("0.005"), D("0"), D("50"),
                        1_800_000_000_000, "OKX_PUBLIC_POSITION_TIERS"),
        MaintenanceTier("OKX_LINEAR_SWAP", "BTC-USDT-SWAP", "2",
                        D("1000000"), D("0.01"), D("0"), D("25"),
                        1_800_000_000_000, "OKX_PUBLIC_POSITION_TIERS"),
    ]


def test_contract_notional_uses_exchange_face_value_multiplier():
    item = spec(multiplier="0.01")
    assert contract_notional(item, D("10"), D("50000")) == D("5000")


def test_contracts_round_down_to_exchange_lot_step_and_enforce_minimums():
    item = spec(multiplier="0.01", step="3", minimum="3", tick="0.1")
    assert floor_to_step(D("10.99"), D("3")) == D("9")
    assert contracts_for_notional(item, D("5000"), D("50000")) == D("9")
    with pytest.raises(DerivativeAccountingError, match="minimum"):
        contracts_for_notional(item, D("100"), D("50000"))


def test_price_rounding_is_directional_and_tick_aligned():
    assert round_price(D("50000.17"), D("0.1"), direction="down") == D("50000.1")
    assert round_price(D("50000.17"), D("0.1"), direction="up") == D("50000.2")


def test_maintenance_tier_selection_is_notional_based():
    assert tier_for_notional(tiers(), D("200000")).tier_id == "1"
    assert tier_for_notional(tiers(), D("500000")).tier_id == "2"
    with pytest.raises(DerivativeAccountingError, match="highest"):
        tier_for_notional(tiers(), D("2000000"))


def test_long_positive_funding_is_a_cash_outflow_and_short_is_inflow():
    item = spec(multiplier="0.01")
    long_flow = funding_cashflow(side="LONG", spec=item, contracts=D("10"),
                                 mark_price=D("50000"), funding_rate=D("0.001"))
    short_flow = funding_cashflow(side="SHORT", spec=item, contracts=D("10"),
                                  mark_price=D("50000"), funding_rate=D("0.001"))
    assert long_flow == D("-5")
    assert short_flow == D("5")


def test_funding_event_replay_is_chronological_and_deduplicated():
    item = spec(multiplier="0.01")
    events = [
        FundingEvent(item.exchange, item.exchange_symbol, 2000, D("0.001"), D("50000")),
        FundingEvent(item.exchange, item.exchange_symbol, 2000, D("0.001"), D("50000")),
        FundingEvent(item.exchange, item.exchange_symbol, 3000, D("-0.001"), D("51000")),
    ]
    total, used = apply_funding_events(side="LONG", spec=item, contracts=D("10"),
                                       events=events, after_ms=1000, through_ms=3000)
    assert len(used) == 2
    assert total == D("0.1")


def test_long_and_short_isolated_liquidation_prices_are_finite_and_opposite_sides():
    item = spec(multiplier="1", minimum="0.001")
    long = liquidation_price(side="LONG", spec=item, contracts=D("0.1"),
                             entry_price=D("50000"), initial_margin=D("500"),
                             maintenance_rate=D("0.005"), estimated_exit_fee_rate=D("0.0005"))
    short = liquidation_price(side="SHORT", spec=item, contracts=D("0.1"),
                              entry_price=D("50000"), initial_margin=D("500"),
                              maintenance_rate=D("0.005"), estimated_exit_fee_rate=D("0.0005"))
    assert D("1") < long < D("50000")
    assert short > D("50000")


def test_position_requires_verified_tier_and_supported_leverage():
    item = spec(multiplier="0.01")
    position = build_isolated_position(spec=item, tiers=tiers(), side="LONG",
                                       contracts=D("10"), entry_price=D("50000"),
                                       leverage=D("5"), fee_rate=D("0.0005"))
    assert position.initial_margin == D("1000")
    assert position.maintenance_rate == D("0.005")
    with pytest.raises(DerivativeAccountingError, match="exceeds verified"):
        build_isolated_position(spec=item, tiers=tiers(), side="LONG",
                                contracts=D("10"), entry_price=D("50000"),
                                leverage=D("100"), fee_rate=D("0.0005"))


def test_missing_historical_funding_mark_is_rejected_not_guessed():
    item = spec()
    events = [FundingEvent(item.exchange, item.exchange_symbol, 2000, D("0.001"), None)]
    with pytest.raises(DerivativeAccountingError, match="no mark price"):
        apply_funding_events(side="LONG", spec=item, contracts=D("10"),
                              events=events, after_ms=1000, through_ms=3000)


def test_one_x_long_has_no_positive_liquidation_price_instead_of_a_fabricated_value():
    item = spec(multiplier="1", step="0.001", minimum="0.001")
    position = build_isolated_position(
        spec=item, tiers=tiers(), side="LONG", contracts=D("0.1"),
        entry_price=D("50000"), leverage=D("1"), fee_rate=D("0.0005")
    )
    assert position.liquidation_price is None
