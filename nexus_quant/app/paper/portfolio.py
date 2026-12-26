from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from app.config import Settings
from app.db import Database
from app.derivatives.accounting import (
    DerivativeAccountingError, build_isolated_position, contract_notional,
    floor_to_step, funding_cashflow, liquidation_price as calculate_liquidation_price, round_price, tier_for_notional,
)
from app.derivatives.models import D, FundingEvent, InstrumentSpec, MaintenanceTier


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _direction(side: str) -> int:
    if side == "LONG":
        return 1
    if side == "SHORT":
        return -1
    raise ValueError("side must be LONG or SHORT")


class RiskRejected(ValueError):
    pass


class PaperPortfolio:
    """Persistent linear-perpetual paper ledger. It has no live-order interface."""

    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.settings = settings
        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO paper_accounts(id,initial_equity,realized_pnl,created_at,updated_at) VALUES(1,?,0,?,?)",
                (settings.paper_equity_usdt, timestamp, timestamp),
            )
            conn.execute(
                "INSERT OR IGNORE INTO paper_risk_state(id,peak_equity,updated_at) VALUES(1,?,?)",
                (settings.paper_equity_usdt, timestamp),
            )
        self.account()

    def _rows(self, conn):
        return conn.execute("SELECT * FROM paper_positions WHERE status='OPEN'").fetchall()

    def _account_snapshot(self, conn) -> dict[str, Any]:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id=1").fetchone()
        open_rows = self._rows(conn)
        unrealized = sum(
            _direction(r["side"]) * (float(r["mark_price"]) - float(r["entry_price"]))
            * float(r["quantity"]) * float(r["contract_multiplier"] or 1)
            for r in open_rows
        )
        equity = float(account["initial_equity"] + account["realized_pnl"] + unrealized)
        peak_row = conn.execute("SELECT peak_equity FROM paper_risk_state WHERE id=1").fetchone()
        peak_equity = float(peak_row["peak_equity"]) if peak_row else float(account["initial_equity"])
        if equity > peak_equity:
            peak_equity = equity
            conn.execute("UPDATE paper_risk_state SET peak_equity=?,updated_at=? WHERE id=1",
                         (peak_equity, now_utc()))
        drawdown_pct = max(0.0, (peak_equity - equity) / peak_equity * 100.0)
        margin = sum(float(r["margin_used"]) for r in open_rows)
        open_risk = sum(
            float(r["risk_at_open"] or 0) if "risk_at_open" in r.keys() and float(r["risk_at_open"] or 0) > 0
            else float(r["quantity"]) * float(r["contract_multiplier"] or 1)
                 * abs(float(r["entry_price"]) - float(r["stop_price"]))
            for r in open_rows
        )
        funding_paid = sum(
            float(r["funding_paid"] or 0) for r in conn.execute("SELECT funding_paid FROM paper_positions").fetchall()
        )
        day_key = datetime.now(timezone.utc).date().isoformat()
        daily_row = conn.execute("SELECT starting_equity FROM paper_daily_snapshots WHERE day_utc=?",
                                 (day_key,)).fetchone()
        if daily_row is None:
            conn.execute("INSERT INTO paper_daily_snapshots(day_utc,starting_equity,created_at) VALUES(?,?,?)",
                         (day_key, equity, now_utc()))
            day_start_equity = equity
        else:
            day_start_equity = float(daily_row["starting_equity"])
        daily_pnl = equity - day_start_equity
        return {
            "currency": "USDT",
            "initial_equity": float(account["initial_equity"]),
            "realized_pnl": float(account["realized_pnl"]),
            "unrealized_pnl": float(unrealized),
            "funding_cashflow_total": float(funding_paid),
            "equity": equity,
            "available_equity": max(0.0, equity - margin),
            "margin_used": float(margin),
            "open_positions": len(open_rows),
            "open_risk_usdt": float(open_risk),
            "daily_pnl": daily_pnl,
            "daily_start_equity": float(day_start_equity),
            "daily_loss_limit_usdt": float(day_start_equity * self.settings.max_daily_loss_pct / 100),
            "peak_equity": peak_equity,
            "drawdown_pct": drawdown_pct,
            "max_drawdown_pct": float(self.settings.max_drawdown_pct),
            "drawdown_limit_reached": drawdown_pct >= self.settings.max_drawdown_pct,
            "execution_mode": "PAPER_ONLY",
            "live_orders": 0,
        }

    def account(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            return self._account_snapshot(conn)

    def positions(self, include_closed: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM paper_positions" + ("" if include_closed else " WHERE status='OPEN'") + " ORDER BY opened_at DESC LIMIT 100"
        with self.db.connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]

    def get_position(self, position_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM paper_positions WHERE position_id=?", (position_id,)).fetchone()
        return dict(row) if row else None

    def open_from_signal(
        self, *, symbol: str, exchange: str, side: str, entry_price: float,
        atr_abs: float, slippage_bps: float | None = None,
        instrument_spec: InstrumentSpec | None = None,
        maintenance_tiers: Iterable[MaintenanceTier] | None = None,
        funding_last_time_ms: int | None = None,
    ) -> dict[str, Any]:
        if side not in {"LONG", "SHORT"}:
            raise RiskRejected("invalid side; expected LONG or SHORT")
        if not math.isfinite(entry_price) or entry_price <= 0:
            raise RiskRejected("entry price must be positive and finite")
        if not math.isfinite(atr_abs) or atr_abs <= 0:
            raise RiskRejected("ATR must be positive and finite")
        if self.settings.require_verified_derivative_tiers and (instrument_spec is None or not maintenance_tiers):
            raise RiskRejected("verified exchange instrument filters and maintenance tiers are required")
        if (instrument_spec is None) != (maintenance_tiers is None):
            raise RiskRejected("instrument specification and maintenance tiers must be supplied together")
        requested_slippage = self.settings.paper_slippage_bps if slippage_bps is None else slippage_bps
        if not math.isfinite(requested_slippage) or not 0 <= requested_slippage <= 500:
            raise RiskRejected("slippage must be finite and between 0 and 500 bps")
        slip = Decimal(str(requested_slippage)) / Decimal("10000")
        fee_rate = Decimal(str(self.settings.paper_fee_bps)) / Decimal("10000")
        position_id = str(uuid.uuid4())
        timestamp = now_utc()

        try:
            if instrument_spec is not None:
                spec = instrument_spec
                tiers = list(maintenance_tiers or [])
                if spec.canonical_symbol != symbol or spec.exchange != exchange:
                    raise RiskRejected("exchange contract specification does not match candidate identity")
                if not spec.source or spec.source.startswith("TEST"):
                    raise RiskRejected("test-only or unverified instrument specification cannot open paper positions")
                now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
                if now_ms - spec.source_timestamp_ms > 86_400_000 or spec.source_timestamp_ms - now_ms > 60_000:
                    raise RiskRejected("exchange instrument specification is stale")
                if not tiers:
                    raise RiskRejected("exchange maintenance tier schedule is empty")
                for tier in tiers:
                    if tier.exchange != exchange or tier.exchange_symbol != spec.exchange_symbol:
                        raise RiskRejected("maintenance tiers do not match the instrument")
                    if not tier.source or tier.source.startswith("TEST"):
                        raise RiskRejected("test-only or unverified maintenance tier cannot open paper positions")
                tick = D(spec.price_tick, "price_tick")
                multiplier = D(spec.base_units_per_contract, "base_units_per_contract")
                raw_fill = D(entry_price, "entry_price") * (Decimal("1") + slip if side == "LONG" else Decimal("1") - slip)
                fill = round_price(raw_fill, tick, direction="up" if side == "LONG" else "down")
                stop_distance = D(atr_abs, "atr_abs") * Decimal("1.5")
                raw_stop = fill - stop_distance if side == "LONG" else fill + stop_distance
                raw_target = fill + stop_distance * Decimal("2") if side == "LONG" else fill - stop_distance * Decimal("2")
                stop = round_price(raw_stop, tick, direction="down" if side == "LONG" else "up")
                target = round_price(raw_target, tick, direction="down" if side == "LONG" else "up")
            else:
                # Local development compatibility only. Production auth startup rejects this mode.
                raw_fill = Decimal(str(entry_price)) * (Decimal("1") + slip if side == "LONG" else Decimal("1") - slip)
                fill = raw_fill
                multiplier = Decimal("1")
                stop_distance = D(atr_abs, "atr_abs") * Decimal("1.5")
                stop = fill - stop_distance if side == "LONG" else fill + stop_distance
                target = fill + stop_distance * Decimal("2") if side == "LONG" else fill - stop_distance * Decimal("2")
                tick = Decimal("0.000001")
                spec = None
                tiers = []
        except (DerivativeAccountingError, ValueError) as exc:
            if isinstance(exc, RiskRejected):
                raise
            raise RiskRejected(str(exc)) from exc

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            snapshot = self._account_snapshot(conn)
            initial = snapshot["initial_equity"]
            equity = snapshot["equity"]
            if equity <= 0:
                raise RiskRejected("account equity is depleted")
            if snapshot["drawdown_limit_reached"]:
                raise RiskRejected("maximum drawdown limit reached; new paper positions are blocked")
            if snapshot["daily_pnl"] <= -snapshot["daily_loss_limit_usdt"]:
                raise RiskRejected("daily loss limit reached; new paper positions are blocked")
            open_rows = self._rows(conn)
            if any(r["symbol"] == symbol for r in open_rows):
                raise RiskRejected("a paper position for this symbol is already open")
            if len(open_rows) >= self.settings.max_open_positions:
                raise RiskRejected("maximum open paper positions reached")

            risk_budget = D(equity * self.settings.max_risk_per_trade_pct / 100, "risk_budget")
            max_notional = D(equity * self.settings.max_position_size_pct / 100, "max_notional")
            round_trip_cost_per_contract = fill * multiplier * (Decimal("2") * fee_rate + Decimal("2") * slip)
            risk_per_contract = stop_distance * multiplier + round_trip_cost_per_contract
            if risk_per_contract <= 0:
                raise RiskRejected("calculated per-contract risk is not positive")
            qty_by_risk = risk_budget / risk_per_contract
            qty_by_size = max_notional / (fill * multiplier)
            raw_qty = min(qty_by_risk, qty_by_size)
            if spec is not None:
                quantity = floor_to_step(raw_qty, D(spec.quantity_step, "quantity_step"))
                if quantity < D(spec.minimum_quantity, "minimum_quantity"):
                    raise RiskRejected("risk-sized contract quantity is below exchange minimum")
                if spec.maximum_quantity is not None and quantity > D(spec.maximum_quantity, "maximum_quantity"):
                    raise RiskRejected("risk-sized contract quantity exceeds exchange maximum")
                notional_decimal = contract_notional(spec, quantity, fill)
                if notional_decimal < D(spec.minimum_notional, "minimum_notional"):
                    raise RiskRejected("risk-sized position is below exchange minimum notional")
                tier = tier_for_notional(tiers, notional_decimal, quantity)
                leverage = min(
                    Decimal(str(self.settings.paper_max_leverage)),
                    D(tier.maximum_leverage, "maximum_leverage"),
                    D(spec.maximum_leverage or tier.maximum_leverage, "instrument maximum leverage"),
                )
                if leverage < 1:
                    raise RiskRejected("verified leverage ceiling is below 1x")
                isolated = build_isolated_position(
                    spec=spec, tiers=tiers, side=side, contracts=quantity,
                    entry_price=fill, leverage=leverage, fee_rate=fee_rate,
                )
                margin_used = isolated.initial_margin
                liquidation = isolated.liquidation_price
                maintenance_rate = isolated.maintenance_rate
                maintenance_deduction = isolated.maintenance_deduction
                instrument_source = spec.source
                tier_source = tier.source
                contract_step = D(spec.quantity_step, "quantity_step")
                price_tick = tick
                notional = notional_decimal
                entry_fee = isolated.entry_fee
            else:
                quantity = raw_qty
                notional = quantity * fill
                leverage = Decimal(str(self.settings.paper_max_leverage))
                margin_used = notional / leverage
                liquidation = None
                maintenance_rate = None
                maintenance_deduction = Decimal("0")
                instrument_source = "LOCAL_DEVELOPMENT_UNVERIFIED"
                tier_source = "LOCAL_DEVELOPMENT_UNVERIFIED"
                contract_step = Decimal("0.000001")
                price_tick = tick
                entry_fee = notional * fee_rate

            estimated_stop_exit_fee = quantity * multiplier * stop * fee_rate
            estimated_adverse_slippage = quantity * multiplier * (fill + stop) * slip
            proposed_risk = (quantity * multiplier * stop_distance + entry_fee
                             + estimated_stop_exit_fee + estimated_adverse_slippage)
            max_portfolio_risk = D(initial * self.settings.max_portfolio_risk_pct / 100, "max_portfolio_risk")
            if snapshot["open_risk_usdt"] + float(proposed_risk) > float(max_portfolio_risk):
                raise RiskRejected("portfolio stop-risk limit would be exceeded")
            if notional <= 0 or notional > max_notional + Decimal("0.00000001"):
                raise RiskRejected("position size exceeds configured notional limit")
            if margin_used > D(snapshot["available_equity"], "available_equity"):
                raise RiskRejected("insufficient unreserved paper equity")
            if stop <= 0 or target <= 0:
                raise RiskRejected("derived stop or target is invalid")

            conn.execute("""INSERT INTO paper_positions
                (position_id,symbol,exchange_name,side,quantity,entry_price,mark_price,stop_price,target_price,
                 notional,margin_used,entry_fee,opened_at,updated_at,status,
                 exchange_symbol,risk_at_open,contract_multiplier,contract_step,price_tick,leverage,maintenance_rate,
                 maintenance_deduction,liquidation_price,instrument_source,tier_source,
                 funding_paid,funding_last_time_ms)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'OPEN',?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (position_id, symbol, exchange, side, float(quantity), float(fill), float(fill),
                 float(stop), float(target), float(notional), float(margin_used), float(entry_fee),
                 timestamp, timestamp, spec.exchange_symbol if spec is not None else symbol,
                 float(proposed_risk), str(multiplier), str(contract_step), str(price_tick),
                 str(leverage), str(maintenance_rate) if maintenance_rate is not None else None,
                 str(maintenance_deduction), str(liquidation) if liquidation is not None else None,
                 instrument_source, tier_source, "0", funding_last_time_ms))
            conn.execute("UPDATE paper_accounts SET realized_pnl=realized_pnl-?,updated_at=? WHERE id=1",
                         (float(entry_fee), timestamp))
            conn.execute("INSERT INTO paper_ledger(occurred_at,position_id,event_type,realized_delta,fee,detail_json) VALUES(?,?,?,?,?,?)",
                         (timestamp, position_id, "PAPER_OPEN", -float(entry_fee), float(entry_fee),
                          json.dumps({
                              "symbol": symbol, "exchange": exchange, "side": side,
                              "entry": str(fill), "quantity_contracts": str(quantity),
                              "base_units_per_contract": str(multiplier),
                              "notional": str(notional), "leverage": str(leverage),
                              "stop": str(stop), "target": str(target),
                              "liquidation_price": str(liquidation) if liquidation is not None else None,
                              "instrument_source": instrument_source, "tier_source": tier_source,
                          }, separators=(",", ":"))))
            conn.commit()
        position = self.get_position(position_id)
        return {"position": position, "account": self.account(),
                "risk_budget_usdt": float(risk_budget),
                "estimated_stop_risk_usdt": float(proposed_risk)}

    def apply_funding_event(self, position_id: str, event: FundingEvent) -> dict[str, Any]:
        position = self.get_position(position_id)
        if not position or position["status"] != "OPEN":
            raise RiskRejected("funding event requires an open paper position")
        if event.exchange != position["exchange_name"] or event.exchange_symbol != position["exchange_symbol"]:
            raise RiskRejected("funding event instrument does not match open position")
        if event.mark_price is None:
            raise RiskRejected("funding mark at settlement timestamp is missing; cashflow not posted")
        if event.funding_time_ms <= 0:
            raise RiskRejected("funding timestamp is invalid")
        if position.get("funding_last_time_ms") is not None and event.funding_time_ms <= int(position["funding_last_time_ms"]):
            return {"status": "DUPLICATE_OR_OLD", "cashflow": 0.0}
        try:
            spec = InstrumentSpec(
                exchange=position["exchange_name"], exchange_symbol=position["exchange_symbol"],
                canonical_symbol=position["symbol"], contract_type="linear", settle_currency="USDT",
                base_units_per_contract=D(position["contract_multiplier"], "contract_multiplier"),
                price_tick=D(position["price_tick"], "price_tick"),
                quantity_step=D(position["contract_step"], "contract_step"),
                minimum_quantity=D(position["contract_step"], "contract_step"),
                minimum_notional=Decimal("0"), maximum_quantity=None, maximum_leverage=None,
                funding_interval_minutes=None, source_timestamp_ms=max(1, event.funding_time_ms),
                source="PERSISTED_OPEN_POSITION_SPEC",
            )
            cashflow = funding_cashflow(
                side=position["side"], spec=spec, contracts=D(position["quantity"], "quantity"),
                mark_price=D(event.mark_price, "funding_mark"), funding_rate=D(event.funding_rate, "funding_rate"),
            )
        except (DerivativeAccountingError, ValueError) as exc:
            raise RiskRejected(str(exc)) from exc
        new_funding_total = D(position["funding_paid"] or "0", "funding_paid") + cashflow
        updated_liquidation = None
        if position.get("maintenance_rate") is not None:
            try:
                updated_liquidation = calculate_liquidation_price(
                    side=position["side"],
                    spec=spec,
                    contracts=D(position["quantity"], "quantity"),
                    entry_price=D(position["entry_price"], "entry_price"),
                    initial_margin=D(position["margin_used"], "margin_used"),
                    maintenance_rate=D(position["maintenance_rate"], "maintenance_rate"),
                    maintenance_deduction=D(position["maintenance_deduction"] or "0", "maintenance_deduction"),
                    accrued_funding=new_funding_total,
                    estimated_exit_fee_rate=Decimal(str(self.settings.paper_fee_bps)) / Decimal("10000"),
                )
            except DerivativeAccountingError as exc:
                if "non-positive" not in str(exc):
                    raise RiskRejected(str(exc)) from exc
        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO paper_funding_events(position_id,funding_time_ms,funding_rate,mark_price,cashflow,source,recorded_at) VALUES(?,?,?,?,?,?,?)",
                    (position_id, event.funding_time_ms, str(event.funding_rate), str(event.mark_price),
                     str(cashflow), event.source, timestamp),
                )
            except Exception as exc:
                if "UNIQUE" in str(exc).upper():
                    conn.rollback()
                    return {"status": "DUPLICATE_OR_OLD", "cashflow": 0.0}
                raise
            conn.execute("UPDATE paper_positions SET funding_paid=?,funding_last_time_ms=?,liquidation_price=?,updated_at=? WHERE position_id=? AND status='OPEN'",
                         (str(new_funding_total), event.funding_time_ms,
                          str(updated_liquidation) if updated_liquidation is not None else None,
                          timestamp, position_id))
            conn.execute("UPDATE paper_accounts SET realized_pnl=realized_pnl+?,updated_at=? WHERE id=1",
                         (float(cashflow), timestamp))
            conn.execute("INSERT INTO paper_ledger(occurred_at,position_id,event_type,realized_delta,fee,detail_json) VALUES(?,?,?,?,?,?)",
                         (timestamp, position_id, "FUNDING_SETTLEMENT", float(cashflow), 0.0,
                          json.dumps({"funding_time_ms": event.funding_time_ms, "funding_rate": str(event.funding_rate),
                                      "mark_price": str(event.mark_price), "source": event.source,
                                      "cashflow": str(cashflow)}, separators=(",", ":"))))
            conn.commit()
        return {"status": "FUNDING_POSTED", "cashflow": float(cashflow),
                "position": self.get_position(position_id), "account": self.account()}

    def mark_or_close(self, position_id: str, market_price: float, *, bid: float | None = None,
                      ask: float | None = None) -> dict[str, Any]:
        if not math.isfinite(market_price) or market_price <= 0:
            raise RiskRejected("mark price must be positive and finite")
        for field, value in (("bid", bid), ("ask", ask)):
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise RiskRejected(f"{field} must be finite and positive when supplied")
        if bid is not None and ask is not None and bid > ask:
            raise RiskRejected("crossed mark quote: bid exceeds ask")
        position = self.get_position(position_id)
        if not position or position["status"] != "OPEN":
            raise RiskRejected("open paper position not found")
        side = position["side"]
        executable = (bid if bid and bid > 0 else market_price) if side == "LONG" else (ask if ask and ask > 0 else market_price)
        liq = float(position["liquidation_price"]) if position.get("liquidation_price") else None
        liquidation_hit = liq is not None and (
            executable <= liq if side == "LONG" else executable >= liq
        )
        stop_hit = executable <= position["stop_price"] if side == "LONG" else executable >= position["stop_price"]
        target_hit = executable >= position["target_price"] if side == "LONG" else executable <= position["target_price"]
        if liquidation_hit:
            return self.close_position(position_id, executable, reason="LIQUIDATION_TRIGGERED")
        if stop_hit or target_hit:
            reason = "STOP_TRIGGERED" if stop_hit else "TARGET_TRIGGERED"
            return self.close_position(position_id, executable, reason=reason)
        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute("UPDATE paper_positions SET mark_price=?,updated_at=? WHERE position_id=? AND status='OPEN'",
                         (executable, timestamp, position_id))
        return {"status": "MARKED", "position": self.get_position(position_id), "account": self.account()}

    def close_position(self, position_id: str, exit_reference: float, *, reason: str = "MANUAL_CLOSE") -> dict[str, Any]:
        if not math.isfinite(exit_reference) or exit_reference <= 0:
            raise RiskRejected("exit price must be positive and finite")
        timestamp = now_utc()
        slip = self.settings.paper_slippage_bps / 10_000
        fee_rate = self.settings.paper_fee_bps / 10_000
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM paper_positions WHERE position_id=? AND status='OPEN'", (position_id,)).fetchone()
            if not row:
                raise RiskRejected("open paper position not found")
            side = row["side"]
            multiplier = float(row["contract_multiplier"] or 1)
            exit_fill = exit_reference * (1 - slip if side == "LONG" else 1 + slip)
            gross = _direction(side) * (exit_fill - row["entry_price"]) * row["quantity"] * multiplier
            exit_fee = exit_fill * row["quantity"] * multiplier * fee_rate
            net = gross - exit_fee
            conn.execute("""UPDATE paper_positions SET mark_price=?,exit_price=?,gross_pnl=?,exit_fee=?,net_pnl=?,
                         closed_at=?,updated_at=?,status='CLOSED' WHERE position_id=?""",
                         (exit_fill, exit_fill, gross, exit_fee, net, timestamp, timestamp, position_id))
            conn.execute("UPDATE paper_accounts SET realized_pnl=realized_pnl+?,updated_at=? WHERE id=1", (net, timestamp))
            conn.execute("INSERT INTO paper_ledger(occurred_at,position_id,event_type,realized_delta,fee,detail_json) VALUES(?,?,?,?,?,?)",
                         (timestamp, position_id, reason, net, exit_fee,
                          json.dumps({"exit": exit_fill, "gross_pnl": gross, "net_pnl": net,
                                      "contract_multiplier": multiplier, "reason": reason}, separators=(",", ":"))))
            conn.commit()
        return {"status": "CLOSED", "reason": reason, "position": self.get_position(position_id), "account": self.account()}
