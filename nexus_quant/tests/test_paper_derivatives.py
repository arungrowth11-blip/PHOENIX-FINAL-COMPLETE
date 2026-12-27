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


def test_exact_decimal_prices_quantity_funding_and_pnl_survive_sqlite_round_trip(tmp_path):
    config=replace(Settings(),paper_equity_usdt=10000,paper_max_leverage=5,
                   require_verified_derivative_tiers=True,paper_fee_bps=5,paper_slippage_bps=3)
    database=Database(tmp_path/"exact-ledger.sqlite3")
    portfolio=PaperPortfolio(database,config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000.17,entry_price_exact="50000.17",
        atr_abs=100.0,atr_abs_exact="100.000000",
        instrument_spec=verified_spec(),maintenance_tiers=verified_tiers(),
        funding_last_time_ms=1_800_000_000_000,
    )
    position=opened["position"]
    # Long market entry is rounded up to the instrument's 0.1 price tick.
    assert position["entry_price_exact"]=="50015.2"
    assert position["contract_quantity_exact"]==str(Decimal(position["contract_quantity_exact"]))
    assert position["contract_multiplier"]=="0.01"
    assert position["notional_exact"]==str(
        Decimal(position["contract_quantity_exact"])*Decimal("0.01")*Decimal("50015.2")
    )

    event=FundingEvent(
        "OKX_LINEAR_SWAP","BTC-USDT-SWAP",1_800_028_800_000,
        Decimal("0.000123456789"),Decimal("50000.123456"),
        "OKX_REALIZED_FUNDING+EXACT_MARK",
    )
    posted=portfolio.apply_funding_event(position["position_id"],event)
    expected_funding=(
        -Decimal(position["contract_quantity_exact"])
        * Decimal("0.01")
        * Decimal("50000.123456")
        * Decimal("0.000123456789")
    )
    assert posted["cashflow_exact"]==str(expected_funding)
    assert portfolio.get_position(position["position_id"])["funding_paid"]==str(expected_funding)

    closed=portfolio.close_position(
        position["position_id"],50990.123,
        exit_reference_exact="50990.123",
    )
    saved=closed["position"]
    assert saved["exit_price_exact"] is not None
    assert saved["gross_pnl_exact"] is not None
    assert saved["exit_fee_exact"] is not None
    assert saved["net_pnl_exact"] is not None
    assert Decimal(saved["net_pnl_exact"]) == (
        Decimal(saved["gross_pnl_exact"])
        - Decimal(saved["entry_fee_exact"])
        - Decimal(saved["exit_fee_exact"])
        + Decimal(saved["funding_paid"])
    )
    with database.connect() as conn:
        ledger=conn.execute(
            "SELECT realized_delta_exact,fee_exact FROM paper_ledger "
            "WHERE position_id=? ORDER BY ledger_id",
            (position["position_id"],),
        ).fetchall()
    assert all(row["realized_delta_exact"] is not None for row in ledger)
    assert all(row["fee_exact"] is not None for row in ledger)
    assert closed["account"]["realized_pnl_exact"]==str(
        Decimal(closed["account"]["realized_pnl_exact"])
    )


def test_liquidation_trigger_uses_mark_price_while_exit_fill_uses_bid_ask(tmp_path):
    config=replace(Settings(),paper_equity_usdt=10000,paper_max_leverage=5,
                   require_verified_derivative_tiers=True)
    database=Database(tmp_path/"mark-liquidation.sqlite3")
    portfolio=PaperPortfolio(database,config)
    opened=portfolio.open_from_signal(
        symbol="BTCUSDT",exchange="OKX_LINEAR_SWAP",side="LONG",
        entry_price=50000,atr_abs=100,instrument_spec=verified_spec(),
        maintenance_tiers=verified_tiers(),funding_last_time_ms=1_800_000_000_000,
    )
    position=opened["position"]
    liquidation=Decimal(position["liquidation_price"])
    # Keep stop/target away from the test quote so only the mark-triggered
    # liquidation condition can close the position.
    with database.connect() as conn:
        conn.execute(
            "UPDATE paper_positions SET stop_price=?,stop_price_exact=?,target_price=?,target_price_exact=? WHERE position_id=?",
            (float(liquidation-Decimal("1000")),str(liquidation-Decimal("1000")),
             float(liquidation+Decimal("1000")),str(liquidation+Decimal("1000")),
             position["position_id"]),
        )
    executable_bid=liquidation+Decimal("10")
    result=portfolio.mark_or_close(
        position["position_id"],float(executable_bid),
        bid=float(executable_bid),ask=float(executable_bid+Decimal("1")),
        market_price_exact=str(executable_bid),bid_exact=str(executable_bid),
        ask_exact=str(executable_bid+Decimal("1")),
        mark_price_exact=str(liquidation-Decimal("1")),
    )
    assert result["status"]=="CLOSED"
    assert result["reason"]=="LIQUIDATION_TRIGGERED"
    # Trigger came from mark below liquidation; exit fill applies adverse long-side
    # slippage to the executable bid, so it can be below the liquidation threshold.
    expected_exit = (executable_bid * (Decimal("1") - Decimal("3") / Decimal("10000"))).quantize(
        Decimal("0.1"), rounding="ROUND_FLOOR"
    )
    assert Decimal(result["position"]["exit_price_exact"]) == expected_exit
    assert Decimal(result["position"]["exit_price_exact"]) < executable_bid
