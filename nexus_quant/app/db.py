from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=20, isolation_level="DEFERRED")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        return connection

    def healthcheck(self) -> bool:
        try:
            if not self.path.is_file():
                return False
            with self.connect() as conn:
                row = conn.execute("PRAGMA quick_check").fetchone()
                return bool(row and row[0] == "ok")
        except sqlite3.Error:
            return False

    def _initialise(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS scans (
                    scan_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, completed_at TEXT NOT NULL,
                    status TEXT NOT NULL, exchange_name TEXT, symbols_requested INTEGER NOT NULL,
                    symbols_scanned INTEGER NOT NULL, candidates INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_scans_completed ON scans(completed_at DESC);
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL,
                    event_type TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_accounts (
                    id INTEGER PRIMARY KEY CHECK(id=1), initial_equity REAL NOT NULL,
                    realized_pnl REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_positions (
                    position_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, exchange_name TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('LONG','SHORT')),
                    quantity REAL NOT NULL CHECK(quantity > 0), entry_price REAL NOT NULL CHECK(entry_price > 0),
                    mark_price REAL NOT NULL CHECK(mark_price > 0), stop_price REAL NOT NULL,
                    target_price REAL NOT NULL, notional REAL NOT NULL, margin_used REAL NOT NULL,
                    entry_fee REAL NOT NULL, opened_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    closed_at TEXT, exit_price REAL, gross_pnl REAL, exit_fee REAL,
                    net_pnl REAL, status TEXT NOT NULL CHECK(status IN ('OPEN','CLOSED'))
                );
                CREATE INDEX IF NOT EXISTS idx_paper_positions_status ON paper_positions(status, opened_at);
                CREATE TABLE IF NOT EXISTS paper_ledger (
                    ledger_id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL,
                    position_id TEXT, event_type TEXT NOT NULL, realized_delta REAL NOT NULL,
                    fee REAL NOT NULL, detail_json TEXT NOT NULL,
                    FOREIGN KEY(position_id) REFERENCES paper_positions(position_id)
                );
                CREATE INDEX IF NOT EXISTS idx_paper_ledger_time ON paper_ledger(occurred_at);
                CREATE TABLE IF NOT EXISTS paper_daily_snapshots (
                    day_utc TEXT PRIMARY KEY, starting_equity REAL NOT NULL CHECK(starting_equity > 0),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_risk_state (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    peak_equity REAL NOT NULL CHECK(peak_equity > 0),
                    updated_at TEXT NOT NULL
                );
            """)
            # Exact-decimal persistence migrations. REAL columns remain for compatibility/UI,
            # while risk and accounting calculations use the canonical TEXT decimal snapshots.
            table_additions = {
                "paper_accounts": {
                    "initial_equity_exact": "TEXT",
                    "realized_pnl_exact": "TEXT",
                },
                "paper_risk_state": {
                    "peak_equity_exact": "TEXT",
                },
                "paper_daily_snapshots": {
                    "starting_equity_exact": "TEXT",
                },
                "paper_ledger": {
                    "realized_delta_exact": "TEXT",
                    "fee_exact": "TEXT",
                },
            }
            for table_name, additions_for_table in table_additions.items():
                existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})")}
                for column_name, declaration in additions_for_table.items():
                    if column_name not in existing:
                        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {declaration}")

            # Idempotent migrations for exact position economics and exchange contract units.
            position_columns = {row["name"] for row in conn.execute("PRAGMA table_info(paper_positions)")}
            additions = {
                "exchange_symbol": "TEXT",
                "risk_at_open": "REAL NOT NULL DEFAULT 0",
                "risk_at_open_exact": "TEXT",
                "contract_quantity_exact": "TEXT",
                "entry_price_exact": "TEXT",
                "mark_price_exact": "TEXT",
                "stop_price_exact": "TEXT",
                "target_price_exact": "TEXT",
                "exit_price_exact": "TEXT",
                "notional_exact": "TEXT",
                "margin_used_exact": "TEXT",
                "entry_fee_exact": "TEXT",
                "exit_fee_exact": "TEXT",
                "gross_pnl_exact": "TEXT",
                "net_pnl_exact": "TEXT",
                "contract_multiplier": "TEXT NOT NULL DEFAULT '1'",
                "contract_step": "TEXT NOT NULL DEFAULT '0.000001'",
                "price_tick": "TEXT NOT NULL DEFAULT '0.000001'",
                "leverage": "TEXT NOT NULL DEFAULT '1'",
                "maintenance_rate": "TEXT",
                "maintenance_deduction": "TEXT NOT NULL DEFAULT '0'",
                "liquidation_price": "TEXT",
                "instrument_source": "TEXT",
                "tier_source": "TEXT",
                "funding_paid": "TEXT NOT NULL DEFAULT '0'",
                "funding_last_time_ms": "INTEGER",
            }
            for name, declaration in additions.items():
                if name not in position_columns:
                    conn.execute(f"ALTER TABLE paper_positions ADD COLUMN {name} {declaration}")
            # Backfill only old rows. These strings preserve the best value recoverable
            # from legacy REAL columns; new entries write source Decimal values directly.
            conn.execute("UPDATE paper_accounts SET initial_equity_exact=CAST(initial_equity AS TEXT) WHERE initial_equity_exact IS NULL")
            conn.execute("UPDATE paper_accounts SET realized_pnl_exact=CAST(realized_pnl AS TEXT) WHERE realized_pnl_exact IS NULL")
            conn.execute("UPDATE paper_risk_state SET peak_equity_exact=CAST(peak_equity AS TEXT) WHERE peak_equity_exact IS NULL")
            conn.execute("UPDATE paper_daily_snapshots SET starting_equity_exact=CAST(starting_equity AS TEXT) WHERE starting_equity_exact IS NULL")
            conn.execute("UPDATE paper_positions SET contract_quantity_exact=CAST(quantity AS TEXT) WHERE contract_quantity_exact IS NULL")
            conn.execute("UPDATE paper_positions SET entry_price_exact=CAST(entry_price AS TEXT) WHERE entry_price_exact IS NULL")
            conn.execute("UPDATE paper_positions SET mark_price_exact=CAST(mark_price AS TEXT) WHERE mark_price_exact IS NULL")
            conn.execute("UPDATE paper_positions SET stop_price_exact=CAST(stop_price AS TEXT) WHERE stop_price_exact IS NULL")
            conn.execute("UPDATE paper_positions SET target_price_exact=CAST(target_price AS TEXT) WHERE target_price_exact IS NULL")
            conn.execute("UPDATE paper_positions SET notional_exact=CAST(notional AS TEXT) WHERE notional_exact IS NULL")
            conn.execute("UPDATE paper_positions SET margin_used_exact=CAST(margin_used AS TEXT) WHERE margin_used_exact IS NULL")
            conn.execute("UPDATE paper_positions SET entry_fee_exact=CAST(entry_fee AS TEXT) WHERE entry_fee_exact IS NULL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS paper_funding_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    position_id TEXT NOT NULL,
                    funding_time_ms INTEGER NOT NULL,
                    funding_rate TEXT NOT NULL,
                    mark_price TEXT NOT NULL,
                    cashflow TEXT NOT NULL,
                    source TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    UNIQUE(position_id, funding_time_ms),
                    FOREIGN KEY(position_id) REFERENCES paper_positions(position_id)
                );
                CREATE INDEX IF NOT EXISTS idx_paper_funding_position
                    ON paper_funding_events(position_id, funding_time_ms);
            """)
            # Safe migration from the earlier scan schema; no destructive table rebuilds.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(scans)")}
            if "duration_ms" not in columns:
                pass

    def save_scan(self, report: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute("""INSERT OR REPLACE INTO scans
                (scan_id, started_at, completed_at, status, exchange_name, symbols_requested,
                 symbols_scanned, candidates, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (report["scan_id"], report["started_at"], report["completed_at"], report["status"],
                 report.get("exchange") or "NONE", report["symbols_requested"], report["symbols_scanned"],
                 report["candidates"], json.dumps(report, separators=(",", ":"))))
            conn.execute("INSERT INTO audit_events (occurred_at,event_type,detail) VALUES (?,?,?)",
                         (report["completed_at"], "SCAN_COMPLETED", f"{report['status']}:{report['scan_id']}"))

    def latest_scan(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT payload_json FROM scans ORDER BY completed_at DESC LIMIT 1").fetchone()
        return json.loads(row["payload_json"]) if row else None

    def recent_scans(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT scan_id,completed_at,status,symbols_scanned,candidates,exchange_name FROM scans ORDER BY completed_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
