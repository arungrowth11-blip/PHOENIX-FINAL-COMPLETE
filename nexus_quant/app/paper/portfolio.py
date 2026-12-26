from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import Settings
from app.db import Database


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _direction(side: str) -> int:
    return 1 if side == "LONG" else -1


class RiskRejected(ValueError):
    pass


class PaperPortfolio:
    """Persistent 1x, fee/slippage-aware paper perpetual ledger. Never submits exchange orders."""

    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.settings = settings
        timestamp = now_utc()
        with self.db.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO paper_accounts(id,initial_equity,realized_pnl,created_at,updated_at) VALUES(1,?,0,?,?)",
                         (settings.paper_equity_usdt, timestamp, timestamp))
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO paper_risk_state(id,peak_equity,updated_at) VALUES(1,?,?)",
                (settings.paper_equity_usdt, timestamp),
            )
        # Establish the current UTC risk day on startup; subsequent restarts retain its baseline.
        self.account()

    def _rows(self, conn):
        return conn.execute("SELECT * FROM paper_positions WHERE status='OPEN'").fetchall()

    def _account_snapshot(self, conn) -> dict[str, Any]:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id=1").fetchone()
        open_rows = self._rows(conn)
        unrealized = sum(_direction(r["side"]) * (r["mark_price"] - r["entry_price"]) * r["quantity"] for r in open_rows)
        equity = float(account["initial_equity"] + account["realized_pnl"] + unrealized)
        peak_row = conn.execute("SELECT peak_equity FROM paper_risk_state WHERE id=1").fetchone()
        peak_equity = float(peak_row["peak_equity"]) if peak_row else float(account["initial_equity"])
        if equity > peak_equity:
            peak_equity = equity
            conn.execute("UPDATE paper_risk_state SET peak_equity=?,updated_at=? WHERE id=1",
                         (peak_equity, now_utc()))
        drawdown_pct = max(0.0, (peak_equity - equity) / peak_equity * 100.0)
        margin = sum(float(r["margin_used"]) for r in open_rows)
        open_risk = sum(float(r["quantity"]) * abs(float(r["entry_price"]) - float(r["stop_price"])) for r in open_rows)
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
            "currency": "USDT", "initial_equity": float(account["initial_equity"]),
            "realized_pnl": float(account["realized_pnl"]), "unrealized_pnl": float(unrealized),
            "equity": equity, "available_equity": max(0.0, equity - margin),
            "margin_used": float(margin), "open_positions": len(open_rows),
            "open_risk_usdt": float(open_risk), "daily_pnl": daily_pnl,
            "daily_start_equity": float(day_start_equity),
            "daily_loss_limit_usdt": float(day_start_equity * self.settings.max_daily_loss_pct / 100),
            "peak_equity": peak_equity, "drawdown_pct": drawdown_pct,
            "max_drawdown_pct": float(self.settings.max_drawdown_pct),
            "drawdown_limit_reached": drawdown_pct >= self.settings.max_drawdown_pct,
            "execution_mode": "PAPER_ONLY", "live_orders": 0,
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

    def open_from_signal(self, *, symbol: str, exchange: str, side: str, entry_price: float,
                         atr_abs: float, slippage_bps: float | None = None) -> dict[str, Any]:
        if side not in {"LONG", "SHORT"}:
            raise RiskRejected("invalid side; expected LONG or SHORT")
        if not math.isfinite(entry_price) or entry_price <= 0:
            raise RiskRejected("entry price must be positive and finite")
        if not math.isfinite(atr_abs) or atr_abs <= 0:
            raise RiskRejected("ATR must be positive and finite")
        requested_slippage = self.settings.paper_slippage_bps if slippage_bps is None else slippage_bps
        if not math.isfinite(requested_slippage) or not 0 <= requested_slippage <= 500:
            raise RiskRejected("slippage must be finite and between 0 and 500 bps")
        slip = requested_slippage / 10_000
        # Apply adverse fill slippage at entry.
        fill = entry_price * (1 + slip if side == "LONG" else 1 - slip)
        stop_distance = 1.5 * atr_abs
        stop = fill - stop_distance if side == "LONG" else fill + stop_distance
        target = fill + 2.0 * stop_distance if side == "LONG" else fill - 2.0 * stop_distance
        fee_rate = self.settings.paper_fee_bps / 10_000
        timestamp = now_utc()
        position_id = str(uuid.uuid4())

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

            risk_budget = equity * self.settings.max_risk_per_trade_pct / 100
            round_trip_cost_per_unit = fill * (2 * fee_rate + 2 * slip)
            risk_per_unit = stop_distance + round_trip_cost_per_unit
            qty_by_risk = risk_budget / risk_per_unit
            max_notional = equity * self.settings.max_position_size_pct / 100
            qty_by_size = max_notional / fill
            quantity = min(qty_by_risk, qty_by_size)
            if not math.isfinite(quantity) or quantity <= 0:
                raise RiskRejected("calculated position quantity is invalid")
            notional = quantity * fill
            margin_used = notional / self.settings.paper_max_leverage
            entry_fee = notional * fee_rate
            estimated_stop_exit_fee = quantity * stop * fee_rate
            estimated_adverse_slippage = quantity * (fill + stop) * slip
            proposed_risk = (quantity * stop_distance + entry_fee +
                             estimated_stop_exit_fee + estimated_adverse_slippage)
            max_portfolio_risk = initial * self.settings.max_portfolio_risk_pct / 100
            if snapshot["open_risk_usdt"] + proposed_risk > max_portfolio_risk:
                raise RiskRejected("portfolio stop-risk limit would be exceeded")
            if notional <= 0 or notional > max_notional + 1e-8:
                raise RiskRejected("position size exceeds configured notional limit")
            if margin_used > snapshot["available_equity"]:
                raise RiskRejected("insufficient unreserved paper equity")
            if stop <= 0 or target <= 0:
                raise RiskRejected("derived stop or target is invalid")

            conn.execute("""INSERT INTO paper_positions
                (position_id,symbol,exchange_name,side,quantity,entry_price,mark_price,stop_price,target_price,
                 notional,margin_used,entry_fee,opened_at,updated_at,status)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'OPEN')""",
                (position_id, symbol, exchange, side, quantity, fill, fill, stop, target,
                 notional, margin_used, entry_fee, timestamp, timestamp))
            conn.execute("UPDATE paper_accounts SET realized_pnl=realized_pnl-?,updated_at=? WHERE id=1", (entry_fee, timestamp))
            conn.execute("INSERT INTO paper_ledger(occurred_at,position_id,event_type,realized_delta,fee,detail_json) VALUES(?,?,?,?,?,?)",
                         (timestamp, position_id, "PAPER_OPEN", -entry_fee, entry_fee,
                          json.dumps({"symbol": symbol, "side": side, "entry": fill, "quantity": quantity,
                                      "stop": stop, "target": target, "notional": notional}, separators=(",", ":"))))
            conn.commit()
        position = self.get_position(position_id)
        return {"position": position, "account": self.account(), "risk_budget_usdt": risk_budget,
                "estimated_stop_risk_usdt": proposed_risk}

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
        stop_hit = executable <= position["stop_price"] if side == "LONG" else executable >= position["stop_price"]
        target_hit = executable >= position["target_price"] if side == "LONG" else executable <= position["target_price"]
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
            exit_fill = exit_reference * (1 - slip if side == "LONG" else 1 + slip)
            gross = _direction(side) * (exit_fill - row["entry_price"]) * row["quantity"]
            exit_fee = exit_fill * row["quantity"] * fee_rate
            net = gross - exit_fee
            conn.execute("""UPDATE paper_positions SET mark_price=?,exit_price=?,gross_pnl=?,exit_fee=?,net_pnl=?,
                         closed_at=?,updated_at=?,status='CLOSED' WHERE position_id=?""",
                         (exit_fill, exit_fill, gross, exit_fee, net, timestamp, timestamp, position_id))
            conn.execute("UPDATE paper_accounts SET realized_pnl=realized_pnl+?,updated_at=? WHERE id=1", (net, timestamp))
            conn.execute("INSERT INTO paper_ledger(occurred_at,position_id,event_type,realized_delta,fee,detail_json) VALUES(?,?,?,?,?,?)",
                         (timestamp, position_id, reason, net, exit_fee,
                          json.dumps({"exit": exit_fill, "gross_pnl": gross, "net_pnl": net}, separators=(",", ":"))))
            conn.commit()
        return {"status": "CLOSED", "reason": reason, "position": self.get_position(position_id), "account": self.account()}
