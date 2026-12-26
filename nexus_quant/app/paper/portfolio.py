from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.config import Settings
from app.db import Database
from app.derivatives.accounting import (
    DerivativeAccountingError,
    build_isolated_position,
    contract_notional,
    floor_to_step,
    funding_cashflow,
    liquidation_price as calculate_liquidation_price,
    round_price,
    tier_for_notional,
)
from app.derivatives.models import D, FundingEvent, InstrumentSpec, MaintenanceTier


ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
BPS = Decimal("10000")


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _dec(value: Any, field: str) -> Decimal:
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise RiskRejected(f"{field} is not a valid decimal") from exc
    if not result.is_finite():
        raise RiskRejected(f"{field} must be finite")
    return result


def _value(row: Any, exact_key: str, legacy_key: str, default: str = "0") -> Decimal:
    exact = row[exact_key] if exact_key in row.keys() else None
    if exact not in (None, ""):
        return _dec(exact, exact_key)
    legacy = row[legacy_key] if legacy_key in row.keys() else None
    return _dec(legacy if legacy is not None else default, legacy_key)


def _direction(side: str) -> Decimal:
    if side == "LONG":
        return ONE
    if side == "SHORT":
        return Decimal("-1")
    raise RiskRejected("side must be LONG or SHORT")


def _float(value: Decimal) -> float:
    return float(value)


class RiskRejected(ValueError):
    pass


class PaperPortfolio:
    """SQLite-backed paper ledger. Exact decimal strings are authoritative; REAL fields are display-compatible mirrors."""

    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.settings = settings
        timestamp = now_utc()
        initial = _dec(settings.paper_equity_usdt, "paper_equity_usdt")
        with self.db.connect() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO paper_accounts
                   (id,initial_equity,realized_pnl,created_at,updated_at,
                    initial_equity_exact,realized_pnl_exact)
                   VALUES(1,?,0,?,?,?,'0')""",
                (_float(initial), timestamp, timestamp, str(initial)),
            )
            conn.execute(
                """INSERT OR IGNORE INTO paper_risk_state
                   (id,peak_equity,updated_at,peak_equity_exact)
                   VALUES(1,?,?,?)""",
                (_float(initial), timestamp, str(initial)),
            )
            # One-way backfill for databases created before the exact ledger columns.
            conn.execute(
                "UPDATE paper_accounts SET initial_equity_exact=CAST(initial_equity AS TEXT) WHERE initial_equity_exact IS NULL"
            )
            conn.execute(
                "UPDATE paper_accounts SET realized_pnl_exact=CAST(realized_pnl AS TEXT) WHERE realized_pnl_exact IS NULL"
            )
        self.account()

    def _rows(self, conn):
        return conn.execute("SELECT * FROM paper_positions WHERE status='OPEN'").fetchall()

    def _account_snapshot(self, conn) -> dict[str, Any]:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id=1").fetchone()
        initial = _value(account, "initial_equity_exact", "initial_equity")
        realized = _value(account, "realized_pnl_exact", "realized_pnl")
        open_rows = self._rows(conn)

        unrealized = ZERO
        margin = ZERO
        open_risk = ZERO
        for row in open_rows:
            quantity = _value(row, "contract_quantity_exact", "quantity")
            multiplier = _value(row, "contract_multiplier", "contract_multiplier", "1")
            entry = _value(row, "entry_price_exact", "entry_price")
            mark = _value(row, "mark_price_exact", "mark_price")
            margin += _value(row, "margin_used_exact", "margin_used")
            risk_exact = row["risk_at_open_exact"] if "risk_at_open_exact" in row.keys() else None
            if risk_exact not in (None, ""):
                open_risk += _dec(risk_exact, "risk_at_open_exact")
            else:
                open_risk += quantity * multiplier * abs(entry - _value(row, "stop_price_exact", "stop_price"))
            unrealized += _direction(row["side"]) * (mark - entry) * quantity * multiplier

        equity = initial + realized + unrealized
        peak_row = conn.execute("SELECT * FROM paper_risk_state WHERE id=1").fetchone()
        peak = _value(peak_row, "peak_equity_exact", "peak_equity", str(initial))
        if equity > peak:
            peak = equity
            conn.execute(
                "UPDATE paper_risk_state SET peak_equity=?,peak_equity_exact=?,updated_at=? WHERE id=1",
                (_float(peak), str(peak), now_utc()),
            )
        drawdown = max(ZERO, (peak - equity) / peak * HUNDRED) if peak > ZERO else ZERO

        funding_total = ZERO
        for row in conn.execute("SELECT funding_paid FROM paper_positions").fetchall():
            funding_total += _dec(row["funding_paid"] or "0", "funding_paid")

        day_key = datetime.now(timezone.utc).date().isoformat()
        daily_row = conn.execute(
            "SELECT * FROM paper_daily_snapshots WHERE day_utc=?", (day_key,)
        ).fetchone()
        if daily_row is None:
            conn.execute(
                """INSERT INTO paper_daily_snapshots
                   (day_utc,starting_equity,created_at,starting_equity_exact)
                   VALUES(?,?,?,?)""",
                (day_key, _float(equity), now_utc(), str(equity)),
            )
            day_start = equity
        else:
            day_start = _value(daily_row, "starting_equity_exact", "starting_equity")
        daily_pnl = equity - day_start
        daily_limit = day_start * _dec(self.settings.max_daily_loss_pct, "max_daily_loss_pct") / HUNDRED

        return {
            "currency": "USDT",
            "initial_equity": _float(initial),
            "realized_pnl": _float(realized),
            "unrealized_pnl": _float(unrealized),
            "funding_cashflow_total": _float(funding_total),
            "equity": _float(equity),
            "available_equity": _float(max(ZERO, equity - margin)),
            "margin_used": _float(margin),
            "open_positions": len(open_rows),
            "open_risk_usdt": _float(open_risk),
            "daily_pnl": _float(daily_pnl),
            "daily_start_equity": _float(day_start),
            "daily_loss_limit_usdt": _float(daily_limit),
            "peak_equity": _float(peak),
            "drawdown_pct": _float(drawdown),
            "max_drawdown_pct": float(self.settings.max_drawdown_pct),
            "drawdown_limit_reached": drawdown >= _dec(self.settings.max_drawdown_pct, "max_drawdown_pct"),
            "execution_mode": "PAPER_ONLY",
            "live_orders": 0,
            # Authoritative ledger values; clients may use these when exact display is required.
            "initial_equity_exact": str(initial),
            "realized_pnl_exact": str(realized),
            "unrealized_pnl_exact": str(unrealized),
            "equity_exact": str(equity),
            "available_equity_exact": str(max(ZERO, equity - margin)),
            "margin_used_exact": str(margin),
            "open_risk_exact": str(open_risk),
            "daily_pnl_exact": str(daily_pnl),
            "funding_cashflow_total_exact": str(funding_total),
        }

    def account(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            return self._account_snapshot(conn)

    def positions(self, include_closed: bool = False) -> list[dict[str, Any]]:
        sql = (
            "SELECT * FROM paper_positions"
            + ("" if include_closed else " WHERE status='OPEN'")
            + " ORDER BY opened_at DESC LIMIT 100"
        )
        with self.db.connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]

    def get_position(self, position_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM paper_positions WHERE position_id=?", (position_id,)
            ).fetchone()
        return dict(row) if row else None

    def _post_realized_delta(self, conn, delta: Decimal, *, fee: Decimal, timestamp: str) -> None:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id=1").fetchone()
        current = _value(account, "realized_pnl_exact", "realized_pnl")
        updated = current + delta
        conn.execute(
            """UPDATE paper_accounts
               SET realized_pnl=?,realized_pnl_exact=?,updated_at=? WHERE id=1""",
            (_float(updated), str(updated), timestamp),
        )

    def _ledger(self, conn, *, timestamp: str, position_id: str, event_type: str,
                realized_delta: Decimal, fee: Decimal, detail: dict[str, Any]) -> None:
        conn.execute(
            """INSERT INTO paper_ledger
               (occurred_at,position_id,event_type,realized_delta,fee,detail_json,
                realized_delta_exact,fee_exact)
               VALUES(?,?,?,?,?,?,?,?)""",
            (timestamp, position_id, event_type, _float(realized_delta), _float(fee),
             json.dumps(detail, separators=(",", ":"), sort_keys=True),
             str(realized_delta), str(fee)),
        )

    def open_from_signal(
        self, *, symbol: str, exchange: str, side: str, entry_price: float,
        atr_abs: float, slippage_bps: float | None = None,
        instrument_spec: InstrumentSpec | None = None,
        maintenance_tiers: Iterable[MaintenanceTier] | None = None,
        funding_last_time_ms: int | None = None,
        entry_price_exact: str | None = None,
        atr_abs_exact: str | None = None,
    ) -> dict[str, Any]:
        if side not in {"LONG", "SHORT"}:
            raise RiskRejected("invalid side; expected LONG or SHORT")
        if not math.isfinite(entry_price) or entry_price <= 0:
            raise RiskRejected("entry price must be positive and finite")
        if not math.isfinite(atr_abs) or atr_abs <= 0:
            raise RiskRejected("ATR must be positive and finite")
        if self.settings.require_verified_derivative_tiers and (
            instrument_spec is None or not maintenance_tiers
        ):
            raise RiskRejected("verified exchange instrument filters and maintenance tiers are required")
        if (instrument_spec is None) != (maintenance_tiers is None):
            raise RiskRejected("instrument specification and maintenance tiers must be supplied together")

        requested_slippage = self.settings.paper_slippage_bps if slippage_bps is None else slippage_bps
        if not math.isfinite(requested_slippage) or not 0 <= requested_slippage <= 500:
            raise RiskRejected("slippage must be finite and between 0 and 500 bps")
        slip = _dec(requested_slippage, "slippage_bps") / BPS
        fee_rate = _dec(self.settings.paper_fee_bps, "paper_fee_bps") / BPS
        source_entry = _dec(entry_price_exact if entry_price_exact not in (None, "") else entry_price, "entry_price")
        atr = _dec(atr_abs_exact if atr_abs_exact not in (None, "") else atr_abs, "atr_abs")
        if source_entry <= ZERO or atr <= ZERO:
            raise RiskRejected("entry price and ATR must be positive")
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
                    if now_ms - tier.source_timestamp_ms > 86_400_000 or tier.source_timestamp_ms - now_ms > 60_000:
                        raise RiskRejected("exchange maintenance tier schedule is stale")
                tick = D(spec.price_tick, "price_tick")
                multiplier = D(spec.base_units_per_contract, "base_units_per_contract")
                raw_fill = source_entry * (ONE + slip if side == "LONG" else ONE - slip)
                fill = round_price(raw_fill, tick, direction="up" if side == "LONG" else "down")
                stop_distance = atr * Decimal("1.5")
                raw_stop = fill - stop_distance if side == "LONG" else fill + stop_distance
                raw_target = fill + stop_distance * Decimal("2") if side == "LONG" else fill - stop_distance * Decimal("2")
                stop = round_price(raw_stop, tick, direction="down" if side == "LONG" else "up")
                target = round_price(raw_target, tick, direction="down" if side == "LONG" else "up")
            else:
                # Local development compatibility only. Authenticated production mode rejects this branch.
                tick = Decimal("0.000001")
                multiplier = ONE
                raw_fill = source_entry * (ONE + slip if side == "LONG" else ONE - slip)
                fill = round_price(raw_fill, tick, direction="up" if side == "LONG" else "down")
                stop_distance = atr * Decimal("1.5")
                stop = round_price(
                    fill - stop_distance if side == "LONG" else fill + stop_distance,
                    tick, direction="down" if side == "LONG" else "up",
                )
                target = round_price(
                    fill + stop_distance * Decimal("2") if side == "LONG" else fill - stop_distance * Decimal("2"),
                    tick, direction="up" if side == "LONG" else "down",
                )
                spec = None
                tiers = []
        except (DerivativeAccountingError, ValueError) as exc:
            if isinstance(exc, RiskRejected):
                raise
            raise RiskRejected(str(exc)) from exc

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            snapshot = self._account_snapshot(conn)
            initial = _dec(snapshot["initial_equity_exact"], "initial_equity")
            equity = _dec(snapshot["equity_exact"], "equity")
            if equity <= ZERO:
                raise RiskRejected("account equity is depleted")
            if snapshot["drawdown_limit_reached"]:
                raise RiskRejected("maximum drawdown limit reached; new paper positions are blocked")
            if _dec(snapshot["daily_pnl_exact"], "daily_pnl") <= -_dec(snapshot["daily_loss_limit_usdt"], "daily_loss_limit"):
                raise RiskRejected("daily loss limit reached; new paper positions are blocked")

            open_rows = self._rows(conn)
            if any(row["symbol"] == symbol for row in open_rows):
                raise RiskRejected("a paper position for this symbol is already open")
            if len(open_rows) >= self.settings.max_open_positions:
                raise RiskRejected("maximum open paper positions reached")

            risk_budget = equity * _dec(self.settings.max_risk_per_trade_pct, "max_risk_per_trade_pct") / HUNDRED
            max_notional = equity * _dec(self.settings.max_position_size_pct, "max_position_size_pct") / HUNDRED
            round_trip_cost_per_contract = fill * multiplier * (Decimal("2") * fee_rate + Decimal("2") * slip)
            risk_per_contract = stop_distance * multiplier + round_trip_cost_per_contract
            if risk_per_contract <= ZERO:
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
                notional = contract_notional(spec, quantity, fill)
                if notional < D(spec.minimum_notional, "minimum_notional"):
                    raise RiskRejected("risk-sized position is below exchange minimum notional")
                tier = tier_for_notional(tiers, notional, quantity)
                leverage = min(
                    _dec(self.settings.paper_max_leverage, "paper_max_leverage"),
                    D(tier.maximum_leverage, "maximum_leverage"),
                    D(spec.maximum_leverage or tier.maximum_leverage, "instrument maximum leverage"),
                )
                if leverage < ONE:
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
                notional = notional
                entry_fee = isolated.entry_fee
            else:
                contract_step = Decimal("0.000001")
                quantity = floor_to_step(raw_qty, contract_step)
                notional = quantity * fill * multiplier
                leverage = _dec(self.settings.paper_max_leverage, "paper_max_leverage")
                margin_used = notional / leverage
                liquidation = None
                maintenance_rate = None
                maintenance_deduction = ZERO
                instrument_source = "LOCAL_DEVELOPMENT_UNVERIFIED"
                tier_source = "LOCAL_DEVELOPMENT_UNVERIFIED"
                entry_fee = notional * fee_rate

            estimated_stop_exit_fee = quantity * multiplier * stop * fee_rate
            estimated_adverse_slippage = quantity * multiplier * (fill + stop) * slip
            proposed_risk = (
                quantity * multiplier * stop_distance
                + entry_fee + estimated_stop_exit_fee + estimated_adverse_slippage
            )
            max_portfolio_risk = initial * _dec(self.settings.max_portfolio_risk_pct, "max_portfolio_risk_pct") / HUNDRED
            open_risk = _dec(snapshot["open_risk_exact"], "open_risk")
            if open_risk + proposed_risk > max_portfolio_risk:
                raise RiskRejected("portfolio stop-risk limit would be exceeded")
            if notional <= ZERO or notional > max_notional + Decimal("0.00000001"):
                raise RiskRejected("position size exceeds configured notional limit")
            if margin_used > _dec(snapshot["available_equity_exact"], "available_equity"):
                raise RiskRejected("insufficient unreserved paper equity")
            if stop <= ZERO or target <= ZERO:
                raise RiskRejected("derived stop or target is invalid")

            columns = [
                "position_id", "symbol", "exchange_name", "side", "quantity",
                "entry_price", "mark_price", "stop_price", "target_price",
                "notional", "margin_used", "entry_fee", "opened_at", "updated_at", "status",
                "exchange_symbol", "risk_at_open", "risk_at_open_exact",
                "contract_quantity_exact", "entry_price_exact", "mark_price_exact",
                "stop_price_exact", "target_price_exact", "exit_price_exact",
                "notional_exact", "margin_used_exact", "entry_fee_exact",
                "exit_fee_exact", "gross_pnl_exact", "net_pnl_exact",
                "contract_multiplier", "contract_step", "price_tick", "leverage",
                "maintenance_rate", "maintenance_deduction", "liquidation_price",
                "instrument_source", "tier_source", "funding_paid", "funding_last_time_ms",
            ]
            values = [
                position_id, symbol, exchange, side, _float(quantity),
                _float(fill), _float(fill), _float(stop), _float(target),
                _float(notional), _float(margin_used), _float(entry_fee), timestamp, timestamp, "OPEN",
                spec.exchange_symbol if spec is not None else symbol, _float(proposed_risk), str(proposed_risk),
                str(quantity), str(fill), str(fill), str(stop), str(target), None,
                str(notional), str(margin_used), str(entry_fee), None, None, None,
                str(multiplier), str(contract_step), str(tick), str(leverage),
                str(maintenance_rate) if maintenance_rate is not None else None,
                str(maintenance_deduction), str(liquidation) if liquidation is not None else None,
                instrument_source, tier_source, "0", funding_last_time_ms,
            ]
            conn.execute(
                f"INSERT INTO paper_positions ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                values,
            )
            self._post_realized_delta(conn, -entry_fee, fee=entry_fee, timestamp=timestamp)
            self._ledger(
                conn, timestamp=timestamp, position_id=position_id, event_type="PAPER_OPEN",
                realized_delta=-entry_fee, fee=entry_fee,
                detail={
                    "symbol": symbol, "exchange": exchange, "side": side,
                    "entry": str(fill), "quantity_contracts": str(quantity),
                    "base_units_per_contract": str(multiplier), "notional": str(notional),
                    "leverage": str(leverage), "stop": str(stop), "target": str(target),
                    "liquidation_price": str(liquidation) if liquidation is not None else None,
                    "instrument_source": instrument_source, "tier_source": tier_source,
                    "precision_storage": "DECIMAL_STRINGS",
                },
            )
            conn.commit()

        position = self.get_position(position_id)
        return {
            "position": position, "account": self.account(),
            "risk_budget_usdt": _float(risk_budget),
            "estimated_stop_risk_usdt": _float(proposed_risk),
            "risk_budget_exact": str(risk_budget),
            "estimated_stop_risk_exact": str(proposed_risk),
        }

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
                minimum_notional=ZERO, maximum_quantity=None, maximum_leverage=None,
                funding_interval_minutes=None, source_timestamp_ms=max(1, event.funding_time_ms),
                source="PERSISTED_OPEN_POSITION_SPEC",
            )
            cashflow = funding_cashflow(
                side=position["side"], spec=spec,
                contracts=_value(position, "contract_quantity_exact", "quantity"),
                mark_price=D(event.mark_price, "funding_mark"),
                funding_rate=D(event.funding_rate, "funding_rate"),
            )
        except (DerivativeAccountingError, ValueError) as exc:
            raise RiskRejected(str(exc)) from exc

        new_funding_total = _value(position, "funding_paid", "funding_paid") + cashflow
        updated_liquidation = None
        if position.get("maintenance_rate") is not None:
            try:
                updated_liquidation = calculate_liquidation_price(
                    side=position["side"], spec=spec,
                    contracts=_value(position, "contract_quantity_exact", "quantity"),
                    entry_price=_value(position, "entry_price_exact", "entry_price"),
                    initial_margin=_value(position, "margin_used_exact", "margin_used"),
                    maintenance_rate=D(position["maintenance_rate"], "maintenance_rate"),
                    maintenance_deduction=D(position["maintenance_deduction"] or "0", "maintenance_deduction"),
                    accrued_funding=new_funding_total,
                    estimated_exit_fee_rate=_dec(self.settings.paper_fee_bps, "paper_fee_bps") / BPS,
                )
            except DerivativeAccountingError as exc:
                if "non-positive" not in str(exc):
                    raise RiskRejected(str(exc)) from exc

        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT * FROM paper_positions WHERE position_id=? AND status='OPEN'",
                (position_id,),
            ).fetchone()
            if not current:
                raise RiskRejected("position was closed while funding was being posted")
            if current["funding_last_time_ms"] is not None and event.funding_time_ms <= int(current["funding_last_time_ms"]):
                conn.rollback()
                return {"status": "DUPLICATE_OR_OLD", "cashflow": 0.0}
            try:
                conn.execute(
                    """INSERT INTO paper_funding_events
                       (position_id,funding_time_ms,funding_rate,mark_price,cashflow,source,recorded_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (position_id, event.funding_time_ms, str(event.funding_rate),
                     str(event.mark_price), str(cashflow), event.source, timestamp),
                )
            except Exception as exc:
                if "UNIQUE" in str(exc).upper():
                    conn.rollback()
                    return {"status": "DUPLICATE_OR_OLD", "cashflow": 0.0}
                raise

            conn.execute(
                """UPDATE paper_positions
                   SET funding_paid=?,funding_last_time_ms=?,liquidation_price=?,updated_at=?
                   WHERE position_id=? AND status='OPEN'""",
                (str(new_funding_total), event.funding_time_ms,
                 str(updated_liquidation) if updated_liquidation is not None else None,
                 timestamp, position_id),
            )
            self._post_realized_delta(conn, cashflow, fee=ZERO, timestamp=timestamp)
            self._ledger(
                conn, timestamp=timestamp, position_id=position_id, event_type="FUNDING_SETTLEMENT",
                realized_delta=cashflow, fee=ZERO,
                detail={
                    "funding_time_ms": event.funding_time_ms, "funding_rate": str(event.funding_rate),
                    "mark_price": str(event.mark_price), "source": event.source,
                    "cashflow": str(cashflow),
                },
            )
            conn.commit()

        return {
            "status": "FUNDING_POSTED", "cashflow": _float(cashflow),
            "cashflow_exact": str(cashflow), "position": self.get_position(position_id),
            "account": self.account(),
        }

    def mark_or_close(
        self, position_id: str, market_price: float, *, bid: float | None = None,
        ask: float | None = None, market_price_exact: str | None = None,
        bid_exact: str | None = None, ask_exact: str | None = None,
        mark_price_exact: str | None = None,
    ) -> dict[str, Any]:
        if not math.isfinite(market_price) or market_price <= 0:
            raise RiskRejected("mark price must be positive and finite")
        for field, value in (("bid", bid), ("ask", ask)):
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise RiskRejected(f"{field} must be finite and positive when supplied")

        last = _dec(market_price_exact if market_price_exact not in (None, "") else market_price, "market_price")
        mark = _dec(mark_price_exact if mark_price_exact not in (None, "") else market_price_exact
                    if market_price_exact not in (None, "") else market_price, "mark_price")
        bid_d = _dec(bid_exact if bid_exact not in (None, "") else bid, "bid") if bid is not None else None
        ask_d = _dec(ask_exact if ask_exact not in (None, "") else ask, "ask") if ask is not None else None
        if bid_d is not None and ask_d is not None and bid_d > ask_d:
            raise RiskRejected("crossed mark quote: bid exceeds ask")

        position = self.get_position(position_id)
        if not position or position["status"] != "OPEN":
            raise RiskRejected("open paper position not found")
        side = position["side"]
        executable = (bid_d if bid_d is not None and bid_d > ZERO else last) if side == "LONG" else (
            ask_d if ask_d is not None and ask_d > ZERO else last
        )
        liquidation = (
            _dec(position["liquidation_price"], "liquidation_price")
            if position.get("liquidation_price") not in (None, "") else None
        )
        stop = _value(position, "stop_price_exact", "stop_price")
        target = _value(position, "target_price_exact", "target_price")
        # Derivative liquidation is mark-price triggered; stop/target execution remains bid/ask based.
        liquidation_hit = liquidation is not None and (
            mark <= liquidation if side == "LONG" else mark >= liquidation
        )
        stop_hit = executable <= stop if side == "LONG" else executable >= stop
        target_hit = executable >= target if side == "LONG" else executable <= target
        if liquidation_hit:
            return self.close_position(position_id, _float(executable), reason="LIQUIDATION_TRIGGERED",
                                       exit_reference_exact=str(executable))
        if stop_hit or target_hit:
            reason = "STOP_TRIGGERED" if stop_hit else "TARGET_TRIGGERED"
            return self.close_position(position_id, _float(executable), reason=reason,
                                       exit_reference_exact=str(executable))

        tick = D(position["price_tick"], "price_tick")
        marked = round_price(mark, tick, direction="down" if side == "LONG" else "up")
        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE paper_positions
                   SET mark_price=?,mark_price_exact=?,updated_at=?
                   WHERE position_id=? AND status='OPEN'""",
                (_float(marked), str(marked), timestamp, position_id),
            )
        snapshot = self.account()
        daily_breach = _dec(snapshot["daily_pnl_exact"], "daily_pnl") <= -_dec(
            snapshot["daily_loss_limit_usdt"], "daily_loss_limit"
        )
        if snapshot["drawdown_limit_reached"]:
            return self.close_position(
                position_id, _float(marked), reason="MAX_DRAWDOWN_BREACH",
                exit_reference_exact=str(marked),
            )
        if daily_breach:
            return self.close_position(
                position_id, _float(marked), reason="MAX_DAILY_LOSS_BREACH",
                exit_reference_exact=str(marked),
            )
        return {"status": "MARKED", "position": self.get_position(position_id), "account": snapshot}

    def close_position(
        self, position_id: str, exit_reference: float, *, reason: str = "MANUAL_CLOSE",
        exit_reference_exact: str | None = None,
    ) -> dict[str, Any]:
        if not math.isfinite(exit_reference) or exit_reference <= 0:
            raise RiskRejected("exit price must be positive and finite")
        reference = _dec(
            exit_reference_exact if exit_reference_exact not in (None, "") else exit_reference,
            "exit_reference",
        )
        if reference <= ZERO:
            raise RiskRejected("exit price must be positive and finite")
        timestamp = now_utc()
        slip = _dec(self.settings.paper_slippage_bps, "paper_slippage_bps") / BPS
        fee_rate = _dec(self.settings.paper_fee_bps, "paper_fee_bps") / BPS

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM paper_positions WHERE position_id=? AND status='OPEN'",
                (position_id,),
            ).fetchone()
            if not row:
                raise RiskRejected("open paper position not found")
            side = row["side"]
            direction = _direction(side)
            quantity = _value(row, "contract_quantity_exact", "quantity")
            multiplier = D(row["contract_multiplier"] or "1", "contract_multiplier")
            entry = _value(row, "entry_price_exact", "entry_price")
            tick = D(row["price_tick"], "price_tick")
            raw_fill = reference * (ONE - slip if side == "LONG" else ONE + slip)
            exit_fill = round_price(raw_fill, tick, direction="down" if side == "LONG" else "up")
            gross = direction * (exit_fill - entry) * quantity * multiplier
            exit_fee = exit_fill * quantity * multiplier * fee_rate
            entry_fee = _value(row, "entry_fee_exact", "entry_fee")
            funding = D(row["funding_paid"] or "0", "funding_paid")
            trade_net = gross - entry_fee - exit_fee + funding
            account_delta = gross - exit_fee

            conn.execute(
                """UPDATE paper_positions
                   SET mark_price=?,mark_price_exact=?,exit_price=?,exit_price_exact=?,
                       gross_pnl=?,gross_pnl_exact=?,exit_fee=?,exit_fee_exact=?,
                       net_pnl=?,net_pnl_exact=?,closed_at=?,updated_at=?,status='CLOSED'
                   WHERE position_id=?""",
                (
                    _float(exit_fill), str(exit_fill), _float(exit_fill), str(exit_fill),
                    _float(gross), str(gross), _float(exit_fee), str(exit_fee),
                    _float(trade_net), str(trade_net), timestamp, timestamp, position_id,
                ),
            )
            self._post_realized_delta(conn, account_delta, fee=exit_fee, timestamp=timestamp)
            self._ledger(
                conn, timestamp=timestamp, position_id=position_id, event_type=reason,
                realized_delta=account_delta, fee=exit_fee,
                detail={
                    "exit": str(exit_fill), "gross_pnl": str(gross),
                    "entry_fee": str(entry_fee), "exit_fee": str(exit_fee),
                    "funding_cashflow": str(funding), "net_pnl": str(trade_net),
                    "contract_quantity": str(quantity),
                    "contract_multiplier": str(multiplier),
                    "reason": reason, "precision_storage": "DECIMAL_STRINGS",
                },
            )
            conn.commit()

        return {
            "status": "CLOSED", "reason": reason, "position": self.get_position(position_id),
            "account": self.account(),
        }
