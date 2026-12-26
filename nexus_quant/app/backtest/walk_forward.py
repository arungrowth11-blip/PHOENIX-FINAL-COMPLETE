from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.backtest.archive import HistoricalDataset
from app.derivatives.accounting import (
    DerivativeAccountingError, build_isolated_position, contract_notional,
    floor_to_step, funding_cashflow,
    liquidation_price as calculate_liquidation_price, round_price,
)
from app.derivatives.models import D
from app.engine.decision import evaluate_market


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    starting_equity_usdt: Decimal = Decimal("10000")
    risk_per_trade_pct: Decimal = Decimal("0.50")
    max_position_notional_pct: Decimal = Decimal("10")
    max_portfolio_risk_pct: Decimal = Decimal("1.50")
    leverage: Decimal = Decimal("1")
    fee_bps_per_side: Decimal = Decimal("5")
    slippage_bps_per_side: Decimal = Decimal("3")
    stop_atr_multiple: Decimal = Decimal("1.5")
    target_r_multiple: Decimal = Decimal("2")
    max_open_positions: int = 1
    max_daily_loss_pct: Decimal = Decimal("2.0")
    max_drawdown_pct: Decimal = Decimal("8.0")


def _ms(text: str) -> int:
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)


def _profit_factor(trades: list[dict[str, Any]]) -> float | None:
    wins = sum(float(item["net_pnl"]) for item in trades if float(item["net_pnl"]) > 0)
    losses = -sum(float(item["net_pnl"]) for item in trades if float(item["net_pnl"]) < 0)
    return wins / losses if losses > 0 else None


def _metrics(trades: list[dict[str, Any]], start_equity: float, end_equity: float,
             equity_curve: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [float(item["net_pnl"]) for item in trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    peak = start_equity
    max_dd = 0.0
    for row in equity_curve:
        peak = max(peak, float(row["equity"]))
        if peak > 0:
            max_dd = max(max_dd, (peak - float(row["equity"])) / peak * 100)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (len(wins) / len(trades) * 100) if trades else None,
        "net_pnl_usdt": end_equity - start_equity,
        "return_pct": ((end_equity / start_equity) - 1) * 100 if start_equity else None,
        "profit_factor": _profit_factor(trades),
        "expectancy_usdt_per_trade": (sum(pnls) / len(pnls)) if pnls else None,
        "average_win_usdt": (sum(wins) / len(wins)) if wins else None,
        "average_loss_usdt": (sum(losses) / len(losses)) if losses else None,
        "max_drawdown_pct": max_dd,
        "funding_cashflow_usdt": sum(float(item.get("funding_cashflow", 0)) for item in trades),
        "fees_usdt": sum(float(item.get("fees", 0)) for item in trades),
    }


def _simulate_fold(dataset: HistoricalDataset, *, test_start_ms: int, test_end_ms: int,
                   config: BacktestConfig) -> dict[str, Any]:
    traded = dataset.candles["30m"]
    marks = {item.open_time_ms: item for item in dataset.mark_candles}
    funding = list(dataset.funding_events)
    interval = 1_800_000
    equity = float(config.starting_equity_usdt)
    peak = equity
    curve = [{"time_ms": test_start_ms, "equity": equity}]
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    funding_index = 0
    daily_key: str | None = None
    daily_start_equity = equity
    daily_lockout = False
    drawdown_lockout = False
    fee_rate = config.fee_bps_per_side / Decimal("10000")
    slip_rate = config.slippage_bps_per_side / Decimal("10000")
    instrument = dataset.instrument
    tiers = dataset.tiers

    # Never generate a signal on a candle that is incomplete at the decision timestamp.
    for index in range(60, len(traded) - 1):
        signal_bar = traded[index]
        next_bar = traded[index + 1]
        decision_time = signal_bar.close_time_ms
        if next_bar.open_time_ms < test_start_ms:
            continue
        if next_bar.open_time_ms >= test_end_ms:
            break
        if position is None and not daily_lockout and not drawdown_lockout:
            history: dict[str, list] = {}
            for tf, rows in dataset.candles.items():
                visible = [row for row in rows if row.close_time_ms <= decision_time]
                if len(visible) < 55:
                    break
                history[tf] = visible
            if len(history) != 3:
                continue
            signal = evaluate_market(dataset.market.symbol, history, dataset.exchange)
            if signal.decision != "CANDIDATE_ONLY" or signal.side not in {"LONG", "SHORT"}:
                continue
            side = signal.side
            raw_entry = Decimal(str(next_bar.open))
            raw_entry *= (Decimal("1") + slip_rate if side == "LONG" else Decimal("1") - slip_rate)
            entry = round_price(raw_entry, instrument.price_tick,
                                direction="up" if side == "LONG" else "down")
            stop_distance = D(signal.atr_abs_30m, "atr_abs_30m") * config.stop_atr_multiple
            raw_stop = entry - stop_distance if side == "LONG" else entry + stop_distance
            raw_target = entry + stop_distance * config.target_r_multiple if side == "LONG" else entry - stop_distance * config.target_r_multiple
            stop = round_price(raw_stop, instrument.price_tick, direction="down" if side == "LONG" else "up")
            target = round_price(raw_target, instrument.price_tick, direction="down" if side == "LONG" else "up")
            effective_risk_pct = min(config.risk_per_trade_pct, config.max_portfolio_risk_pct)
            risk_budget = Decimal(str(equity)) * effective_risk_pct / Decimal("100")
            max_notional = Decimal(str(equity)) * config.max_position_notional_pct / Decimal("100")
            risk_per_contract = abs(entry - stop) * instrument.base_units_per_contract + entry * instrument.base_units_per_contract * (fee_rate * 2 + slip_rate * 2)
            qty_by_risk = risk_budget / risk_per_contract
            qty_by_size = max_notional / (entry * instrument.base_units_per_contract)
            quantity = floor_to_step(min(qty_by_risk, qty_by_size), instrument.quantity_step)
            if quantity < instrument.minimum_quantity:
                continue
            notional = contract_notional(instrument, quantity, entry)
            if notional < instrument.minimum_notional:
                continue
            try:
                isolated = build_isolated_position(
                    spec=instrument, tiers=tiers, side=side, contracts=quantity,
                    entry_price=entry, leverage=config.leverage, fee_rate=fee_rate,
                )
            except DerivativeAccountingError:
                continue
            if isolated.initial_margin > Decimal(str(equity)):
                continue
            entry_fee = isolated.entry_fee
            equity -= float(entry_fee)
            position = {
                "position_id": str(uuid.uuid4()), "side": side, "quantity": quantity,
                "entry_price": entry, "entry_time_ms": next_bar.open_time_ms,
                "stop": stop, "target": target, "liquidation_price": isolated.liquidation_price,
                "initial_margin": isolated.initial_margin,
                "maintenance_rate": isolated.maintenance_rate,
                "maintenance_deduction": isolated.maintenance_deduction,
                "entry_fee": entry_fee, "funding": Decimal("0"), "exit_fee": Decimal("0"),
                "fees": entry_fee, "notional": notional,
            }
            funding_index = 0
            while funding_index < len(funding) and funding[funding_index].funding_time_ms <= next_bar.open_time_ms:
                funding_index += 1

        if position is None:
            continue
        # Settlement is charged when its timestamp falls in this candle after entry.
        while funding_index < len(funding):
            event = funding[funding_index]
            if event.funding_time_ms > next_bar.close_time_ms:
                break
            funding_index += 1
            if event.funding_time_ms <= position["entry_time_ms"] or event.mark_price is None:
                continue
            cashflow = funding_cashflow(
                side=position["side"], spec=instrument,
                contracts=position["quantity"], mark_price=event.mark_price,
                funding_rate=event.funding_rate,
            )
            position["funding"] += cashflow
            equity += float(cashflow)
            # Funding changes isolated wallet equity and therefore the liquidation threshold.
            # Recompute with the same accounting equation as the paper ledger.
            try:
                position["liquidation_price"] = calculate_liquidation_price(
                    side=position["side"], spec=instrument,
                    contracts=position["quantity"], entry_price=position["entry_price"],
                    initial_margin=position["initial_margin"],
                    maintenance_rate=position["maintenance_rate"],
                    maintenance_deduction=position["maintenance_deduction"],
                    accrued_funding=position["funding"],
                    estimated_exit_fee_rate=fee_rate,
                )
            except DerivativeAccountingError as exc:
                if "non-positive" in str(exc):
                    position["liquidation_price"] = None
                else:
                    raise

        mark = marks.get(next_bar.open_time_ms)
        if mark is None:
            raise ValueError(f"Missing aligned mark-price candle at {next_bar.open_time_ms}")
        side = position["side"]
        liquidation = position["liquidation_price"]
        liq_hit = liquidation is not None and (
            mark.low <= float(liquidation) if side == "LONG" else mark.high >= float(liquidation)
        )
        stop_hit = next_bar.low <= float(position["stop"]) if side == "LONG" else next_bar.high >= float(position["stop"])
        target_hit = next_bar.high >= float(position["target"]) if side == "LONG" else next_bar.low <= float(position["target"])
        reason = None
        exit_reference: Decimal | None = None
        if liq_hit:
            reason = "LIQUIDATION_TRIGGERED"
            exit_reference = Decimal(str(liquidation))
        elif stop_hit:
            reason = "STOP_TRIGGERED"
            # When both barriers are touched in the same bar, the adverse stop wins.
            exit_reference = Decimal(str(min(next_bar.open, float(position["stop"])) if side == "LONG"
                                         else max(next_bar.open, float(position["stop"]))))
        elif target_hit:
            reason = "TARGET_TRIGGERED"
            exit_reference = Decimal(str(max(next_bar.open, float(position["target"])) if side == "LONG"
                                         else min(next_bar.open, float(position["target"]))))
        if reason and exit_reference is not None:
            exit_fill = exit_reference * (Decimal("1") - slip_rate if side == "LONG" else Decimal("1") + slip_rate)
            gross = (exit_fill - position["entry_price"]) * position["quantity"] * instrument.base_units_per_contract
            if side == "SHORT":
                gross = -gross
            exit_fee = exit_fill * position["quantity"] * instrument.base_units_per_contract * fee_rate
            net = gross - exit_fee - position["entry_fee"] + position["funding"]
            equity += float(gross - exit_fee)
            position["fees"] += exit_fee
            position["exit_fee"] = exit_fee
            trades.append({
                "position_id": position["position_id"], "side": side,
                "entry_time_ms": position["entry_time_ms"], "exit_time_ms": next_bar.close_time_ms,
                "entry_price": float(position["entry_price"]), "exit_price": float(exit_fill),
                "contracts": float(position["quantity"]), "base_units_per_contract": float(instrument.base_units_per_contract),
                "notional_usdt": float(position["notional"]), "reason": reason,
                "gross_pnl": float(gross), "funding_cashflow": float(position["funding"]),
                "fees": float(position["fees"]), "net_pnl": float(net),
            })
            position = None
        marked_equity = equity
        if position is not None:
            # Conservative intrabar mark-to-market at the adverse mark-price extreme.
            adverse_mark = Decimal(str(mark.low if position["side"] == "LONG" else mark.high))
            direction = Decimal("1") if position["side"] == "LONG" else Decimal("-1")
            unrealized = direction * (adverse_mark - position["entry_price"]) * position["quantity"] * instrument.base_units_per_contract
            estimated_close_fee = adverse_mark * position["quantity"] * instrument.base_units_per_contract * fee_rate
            marked_equity = equity + float(unrealized - estimated_close_fee)
        peak = max(peak, marked_equity)
        candle_day = datetime.fromtimestamp(next_bar.close_time_ms / 1000, tz=timezone.utc).date().isoformat()
        if candle_day != daily_key:
            daily_key = candle_day
            daily_start_equity = marked_equity
            daily_lockout = False
        if daily_start_equity > 0 and marked_equity <= daily_start_equity * (1 - float(config.max_daily_loss_pct) / 100):
            daily_lockout = True
        if peak > 0 and (peak - marked_equity) / peak * 100 >= float(config.max_drawdown_pct):
            drawdown_lockout = True

        # The risk circuit-breakers flatten the open isolated position at the
        # adverse mark extreme; they are not merely "no-new-entry" flags.
        if position is not None and (daily_lockout or drawdown_lockout):
            side = position["side"]
            adverse_reference = Decimal(str(mark.low if side == "LONG" else mark.high))
            exit_fill = adverse_reference * (
                Decimal("1") - slip_rate if side == "LONG" else Decimal("1") + slip_rate
            )
            exit_fill = round_price(
                exit_fill, instrument.price_tick,
                direction="down" if side == "LONG" else "up",
            )
            direction = Decimal("1") if side == "LONG" else Decimal("-1")
            gross = direction * (exit_fill - position["entry_price"]) * position["quantity"] * instrument.base_units_per_contract
            exit_fee = exit_fill * position["quantity"] * instrument.base_units_per_contract * fee_rate
            net = gross - exit_fee - position["entry_fee"] + position["funding"]
            equity += float(gross - exit_fee)
            position["fees"] += exit_fee
            trades.append({
                "position_id": position["position_id"], "side": side,
                "entry_time_ms": position["entry_time_ms"], "exit_time_ms": next_bar.close_time_ms,
                "entry_price": float(position["entry_price"]), "exit_price": float(exit_fill),
                "contracts": float(position["quantity"]),
                "base_units_per_contract": float(instrument.base_units_per_contract),
                "notional_usdt": float(position["notional"]),
                "reason": "MAX_DRAWDOWN_BREACH" if drawdown_lockout else "MAX_DAILY_LOSS_BREACH",
                "gross_pnl": float(gross), "funding_cashflow": float(position["funding"]),
                "fees": float(position["fees"] + exit_fee), "net_pnl": float(net),
            })
            position = None
            marked_equity = equity
        curve.append({"time_ms": next_bar.close_time_ms, "equity": marked_equity,
                      "daily_lockout": daily_lockout, "drawdown_lockout": drawdown_lockout})

    # Close any remaining OOS position at the final completed close; no trade is carried beyond the fold.
    if position is not None:
        last_bar = next(row for row in reversed(traded) if row.close_time_ms < test_end_ms)
        side = position["side"]
        reference = Decimal(str(last_bar.close))
        exit_fill = reference * (Decimal("1") - slip_rate if side == "LONG" else Decimal("1") + slip_rate)
        gross = (exit_fill - position["entry_price"]) * position["quantity"] * instrument.base_units_per_contract
        if side == "SHORT":
            gross = -gross
        exit_fee = exit_fill * position["quantity"] * instrument.base_units_per_contract * fee_rate
        net = gross - exit_fee - position["entry_fee"] + position["funding"]
        equity += float(gross - exit_fee)
        position["fees"] += exit_fee
        trades.append({
            "position_id": position["position_id"], "side": side,
            "entry_time_ms": position["entry_time_ms"], "exit_time_ms": last_bar.close_time_ms,
            "entry_price": float(position["entry_price"]), "exit_price": float(exit_fill),
            "contracts": float(position["quantity"]), "base_units_per_contract": float(instrument.base_units_per_contract),
            "notional_usdt": float(position["notional"]), "reason": "FOLD_END_CLOSE",
            "gross_pnl": float(gross), "funding_cashflow": float(position["funding"]),
            "fees": float(position["fees"]), "net_pnl": float(net),
        })
        curve.append({"time_ms": last_bar.close_time_ms, "equity": equity,
                      "daily_lockout": daily_lockout, "drawdown_lockout": drawdown_lockout})
    return {
        "test_start_ms": test_start_ms, "test_end_ms": test_end_ms,
        "start_equity_usdt": float(config.starting_equity_usdt),
        "end_equity_usdt": equity,
        "metrics": _metrics(trades, float(config.starting_equity_usdt), equity, curve),
        "trades": trades, "equity_curve": curve,
    }


def _aggregate_fold_curves(folds: list[dict[str, Any]], total_start_equity: float,
                           per_fold_start_equity: float) -> list[dict[str, Any]]:
    """Aggregate independent fold accounts without resetting the portfolio baseline."""
    curve: list[dict[str, Any]] = []
    accumulated_pnl = 0.0
    for fold in folds:
        for row in fold.get("equity_curve", [])[1:]:
            fold_pnl = float(row["equity"]) - per_fold_start_equity
            curve.append({
                "time_ms": row.get("time_ms"),
                "equity": total_start_equity + accumulated_pnl + fold_pnl,
            })
        accumulated_pnl += float(fold["end_equity_usdt"]) - per_fold_start_equity
    return curve


def run_walk_forward(dataset: HistoricalDataset, *, training_days: int = 30,
                     test_days: int = 30, config: BacktestConfig | None = None) -> dict[str, Any]:
    """Chronological expanding-context / rolling OOS evaluation with no parameter tuning."""
    config = config or BacktestConfig()
    bars = dataset.candles["30m"]
    actual_start = bars[0].open_time_ms
    actual_end = bars[-1].close_time_ms + 1
    day = 86_400_000
    first_test = actual_start + training_days * day
    folds = []
    cursor = first_test
    while cursor + test_days * day <= actual_end:
        test_end = cursor + test_days * day
        fold = _simulate_fold(dataset, test_start_ms=cursor, test_end_ms=test_end, config=config)
        fold["fold"] = len(folds) + 1
        fold["training_context_start_ms"] = actual_start
        fold["training_context_end_ms"] = cursor
        fold["training_context_bars"] = sum(1 for row in bars if row.open_time_ms < cursor)
        folds.append(fold)
        cursor = test_end
    if not folds:
        raise ValueError(
            f"Not enough historical data for one OOS fold: need at least {training_days+test_days} days, "
            f"dataset contains {(actual_end-actual_start)/day:.1f} days"
        )
    all_trades = [trade for fold in folds for trade in fold["trades"]]
    all_start = float(config.starting_equity_usdt)
    combined_net = sum(float(trade["net_pnl"]) for trade in all_trades)
    combined_end = all_start + combined_net
    return {
        "report_format": "NEXUS_WALK_FORWARD_OOS_V1",
        "dataset_id": dataset.dataset_id,
        "source": dataset.source,
        "exchange": dataset.exchange,
        "symbol": dataset.market.symbol,
        "contract_type": dataset.instrument.contract_type,
        "settle_currency": dataset.instrument.settle_currency,
        "data_start_ms": actual_start,
        "data_end_ms": actual_end,
        "captured_at": dataset.captured_at,
        "training_context_days": training_days,
        "oos_test_days_per_fold": test_days,
        "strategy": {
            "name": "NEXUS_MULTI_TIMEFRAME_TREND_FILTER",
            "version": "0.3.0",
            "timeframes": ["4h", "1h", "30m"],
            "signal_rules": "fixed EMA20/EMA50 alignment with RSI14 bands and ATR14 volatility ceiling; no fitting in this report",
            "entry": "next 30m bar open after confirmed signal candle close",
            "intrabar_order": "liquidation first; stop before target if both touched; gap-aware open fill",
        },
        "execution_assumptions": {
            "leverage": str(config.leverage),
            "risk_per_trade_pct": str(min(config.risk_per_trade_pct, config.max_portfolio_risk_pct)),
            "max_daily_loss_pct": str(config.max_daily_loss_pct),
            "max_drawdown_pct": str(config.max_drawdown_pct),
            "max_position_notional_pct": str(config.max_position_notional_pct),
            "fee_bps_per_side": str(config.fee_bps_per_side),
            "slippage_bps_per_side": str(config.slippage_bps_per_side),
            "funding": "historical realized funding, charged at exchange timestamp using historical mark price",
            "maintenance_tier_basis": "current snapshot captured with dataset; not a historical tier reconstruction",
        },
        "limitations": [
            "No order-book depth or size-dependent market impact.",
            "No partial fills, liquidation engine penalties, insurance-fund or ADL simulation.",
            "Maintenance tiers are the current public snapshot at collection time, not historical tier snapshots.",
            "Funding mark price is sampled from the one-minute mark candle open at the funding timestamp; missing marks invalidate the dataset.",
            "Only one isolated position at a time; no portfolio correlation or cross-margin netting.",
            "OOS results are historical simulations, not a guarantee, forecast, or proof of future profitability.",
        ],
        "combined_oos_metrics": {
            **_metrics(
                all_trades,
                all_start * len(folds),
                all_start * len(folds) + combined_net,
                [{"equity": all_start * len(folds)}] + _aggregate_fold_curves(
                    folds, all_start * len(folds), all_start
                ),
            ),
            "independent_fold_average_return_pct": (
                sum(fold["metrics"]["return_pct"] or 0.0 for fold in folds) / len(folds)
            ),
            "worst_fold_drawdown_pct": max(fold["metrics"]["max_drawdown_pct"] for fold in folds),
            "aggregation_basis": "sum of independent fold PnL divided by aggregate starting capital; each fold starts from the same reference equity",
        },
        "folds": folds,
    }
