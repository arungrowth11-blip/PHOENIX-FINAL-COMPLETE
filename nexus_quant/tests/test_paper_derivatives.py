from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.config import Settings
from app.db import Database
from app.derivatives.models import FundingEvent, InstrumentSpec, MaintenanceTier
from app.paper.portfolio import PaperPortfolio, RiskRejected


def verified_spec():
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    return InstrumentSpec(
        exchange="OKX_LINEAR_SWAP", exchange_symbol="BTC-USDT-SWAP",
        canonical_symbol="BTCUSDT", contract_type="linear", settle_currency="USDT",
        base_units_per_contract=Decimal("0.01"), price_tick=Decimal("0.1"),
        quantity_step=Decimal("1"), minimum_quantity=Decimal("1"),
        minimum_notional=Decimal("5"), maximum_quantity=Decimal("10000"),
        maximum_leverage=Decimal("50"), funding_interval_minutes=480,
        source_timestamp_ms=now_ms, source="OKX_V5_PUBLIC_INSTRUMENTS",
    )


def verified_tiers():
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    return [
        MaintenanceTier(
            "OKX_LINEAR_SWAP", "BTC-USDT-SWAP", "1",
            Decimal("1000000"), Decimal("0.005"), Decimal("0"),
            Decimal("50"), now_ms, "OKX_V5_PUBLIC_POSITION_TIERS",
            Decimal("10000"),
        )
    ]


def test_contract_sized_open_tracks_base_multiplier_and_verified_liquidation(tmp_path):
    config=replace(Settings(),paper_equity_usdt=10000,paper_max_leverage=5,
                   require_verified_derivative_tiers=True)
    portfolio=PaperPortfolio(Database(tmp_path/"contracts.sqlite3"),config)
    result=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000.0,atr_abs=100.0,instrument_spec=verified_spec(),
        maintenance_tiers=verified_tiers(),funding_last_time_ms=1_800_000_000_000,
    )
    position=result["position"]
    assert position["exchange_symbol"]=="BTC-USDT-SWAP"
    assert position["contract_multiplier"]=="0.01"
    assert position["quantity"]>=1
    assert position["notional"]<2000
    assert position["liquidation_price"] is not None
    assert 0<float(position["liquidation_price"])<position["entry_price"]
    assert position["maintenance_rate"]=="0.005"
    assert result["account"]["live_orders"]==0


def test_funding_cashflow_is_persisted_once_and_reflected_in_equity(tmp_path):
    config=replace(Settings(),paper_equity_usdt=10000,paper_max_leverage=5,
                   require_verified_derivative_tiers=True)
    portfolio=PaperPortfolio(Database(tmp_path/"funding.sqlite3"),config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000.0,atr_abs=100.0,instrument_spec=verified_spec(),
        maintenance_tiers=verified_tiers(),funding_last_time_ms=1_800_000_000_000,
    )
    position=opened["position"]
    event=FundingEvent("OKX_LINEAR_SWAP","BTC-USDT-SWAP",
                       1_800_028_800_000,Decimal("0.001"),Decimal("50000"),
                       "OKX_FUNDING_HISTORY+MARK_CANDLE_OPEN_AT_FUNDING_MINUTE")
    before=portfolio.account()["realized_pnl"]
    result=portfolio.apply_funding_event(position["position_id"],event)
    assert result["status"]=="FUNDING_POSTED"
    assert result["cashflow"]<0
    after=portfolio.account()["realized_pnl"]
    assert after<before
    duplicate=portfolio.apply_funding_event(position["position_id"],event)
    assert duplicate["status"]=="DUPLICATE_OR_OLD"
    assert duplicate["cashflow"]==0
    assert portfolio.get_position(position["position_id"])["funding_last_time_ms"]==event.funding_time_ms
    with portfolio.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_funding_events").fetchone()[0]==1


def test_liquidation_is_checked_before_stop_or_target(tmp_path):
    config=replace(Settings(),paper_equity_usdt=10000,paper_max_leverage=5,
                   require_verified_derivative_tiers=True)
    portfolio=PaperPortfolio(Database(tmp_path/"liquidation.sqlite3"),config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000.0,atr_abs=100.0,instrument_spec=verified_spec(),
        maintenance_tiers=verified_tiers(),funding_last_time_ms=1_800_000_000_000,
    )
    position=opened["position"]
    liq=float(position["liquidation_price"])
    result=portfolio.mark_or_close(position["position_id"],liq-1,bid=liq-1,ask=liq+1)
    assert result["status"]=="CLOSED"
    assert result["reason"]=="LIQUIDATION_TRIGGERED"
    assert result["position"]["status"]=="CLOSED"


def test_verified_derivative_tiers_are_mandatory_when_configured(tmp_path):
    config=replace(Settings(),require_verified_derivative_tiers=True)
    portfolio=PaperPortfolio(Database(tmp_path/"tiers-required.sqlite3"),config)
    with pytest.raises(RiskRejected,match="verified exchange instrument filters"):
        portfolio.open_from_signal(symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",
                                   side="LONG",entry_price=50000,atr_abs=100)
