# database.py — SQLite + WAL + migration foundation
# ---------------------------------------------------------------------------
# Provides a parameterised SQLite connection with WAL journal mode,
# schema migration tracking, and timestamp validation.
# All data access goes through this layer; raw sqlite3 is not used
# directly in the core application code.

import sqlite3
from pathlib import Path
from contextlib import contextmanager
from typing import Optional, Any, List, Dict, Iterator

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION_TABLE = "schema_migrations"
DEFAULT_DB_PATH = Path("runtime/state/phoenix.db")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _connect(db_path: Path) -> sqlite3.Connection:
    """Create a SQLite connection with WAL mode and reasonable defaults."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")  # Faster than FULL, still safe
    conn.execute("PRAGMA cache_size=-64000")  # 64MB cache
    conn.execute("PRAGMA foreign_keys=OFF")  # We manage referentials ourselves
    return conn


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    """Create the schema_migrations table if it does not exist."""
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SCHEMA_VERSION_TABLE} (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class Database:
    """Wrapper around a SQLite connection with WAL and migration support.

    Usage:
        db = Database(Path("data/phoenix.db"))
        db.init()
        # ... execute queries ...
        db.close()
    """

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._closed: bool = False

    # ------------------------------------------------------------------
    def init(self) -> None:
        """Open the connection, enable WAL, and run pending migrations."""
        if self._closed:
            # Re-open a previously closed connection.
            self._conn = _connect(self.db_path)
            _ensure_migrations_table(self._conn)
            self._closed = False
            return

        self._conn = _connect(self.db_path)
        _ensure_migrations_table(self._conn)
        self._apply_pending_migrations()

    # ------------------------------------------------------------------
    def _apply_pending_migrations(self) -> None:
        """Apply any migrations that have not yet been recorded.

        Migration numbering is sequential (1, 2, 3, ...). Each migration
        is a SQL file or inline script stored under docs/migrations/.
        For Batch 1 we embed the initial schema here.
        """
        # Record version 0 as "already applied" so the first migration
        # starts at version 1.
        self._record_version(0)

        # Batch 1 initial schema migration
        self._migration_1_initial_schema()

    # ------------------------------------------------------------------
    def _migration_1_initial_schema(self) -> None:
        """Batch 1: Initial schema with core tables.

        Tables:
          - candles: observed OHLCV candles from exchanges (confirmed only)
          - signals: generated trading signals with regime tag
          - regime_states: hidden-state estimation from HMM
          - audit_log: structured audit trail for paper-trading events
        """
        # Candles table — confirmed/confined OHLCV
        self._require_connection().execute(
            """
            CREATE TABLE IF NOT EXISTS candles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                open_time TEXT NOT NULL,
                close_time TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                quote_volume REAL,
                source_exchange TEXT,
                status TEXT NOT NULL DEFAULT 'confirmed',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(symbol, timeframe, open_time)
            )
            """
        )

        # Signals table — generated signals with regime and outcome
        self._require_connection().execute(
            """
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                candle_id INTEGER REFERENCES candles(id),
                outcome TEXT NOT NULL DEFAULT 'UNKNOWN',
                regime TEXT NOT NULL DEFAULT 'UNKNOWN',
                confidence REAL NOT NULL DEFAULT 0.0,
                direction TEXT NOT NULL DEFAULT 'UNKNOWN',
                score REAL NOT NULL DEFAULT 0.0,
                generated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                executed_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                UNIQUE(symbol, timeframe, candle_id)
            )
            """
        )

        # Regime states table — HMM-derived hidden state per symbol
        self._require_connection().execute(
            """
            CREATE TABLE IF NOT EXISTS regime_states (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                regime TEXT NOT NULL DEFAULT 'UNKNOWN',
                adx REAL,
                ema_fast REAL,
                ema_slow REAL,
                volatility REAL,
                timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(symbol, timestamp)
            )
            """
        )

        # Audit log — structured JSON for any paper-trading event
        self._require_connection().execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                symbol TEXT,
                payload TEXT NOT NULL DEFAULT '{}',
                correlation_id TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )

        # Committed versions
        self._record_version(1)
        self._record_version(2)
        self._record_version(3)

        self._require_connection().commit()

    # ------------------------------------------------------------------
    def _record_version(self, version: int) -> None:
        """Record that a schema migration version has been applied."""
        self._require_connection().execute(
            f"""
            INSERT OR IGNORE INTO {SCHEMA_VERSION_TABLE} (version) VALUES (?)
            """,
            (version,),
        )

    # ---------------------------------------------------------------------------
    # Query helpers
    # ---------------------------------------------------------------------------

    def _ensure_connected(self) -> None:
        """Ensure the connection is open; re-open if closed."""
        if self._closed or self._conn is None:
            self._conn = _connect(self.db_path)
            _ensure_migrations_table(self._conn)

    def _require_connection(self) -> sqlite3.Connection:
        """Return an active SQLite connection or fail closed."""
        self._ensure_connected()
        conn = self._conn
        if conn is None:
            raise RuntimeError("PHOENIX database connection is unavailable")
        return conn

    def fetchall(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
    ) -> List[Dict[str, Any]]:
        """Execute a SELECT and return rows as dicts."""
        self._ensure_connected()
        cur = self._require_connection().execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def fetchone(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
    ) -> Optional[Dict[str, Any]]:
        """Execute a SELECT and return a single row as dict, or None."""
        self._ensure_connected()
        cur = self._require_connection().execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description] if cur.description else []
        return dict(zip(cols, row))

    def execute(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
    ) -> int:
        """Execute an INSERT/UPDATE/DELETE. Returns rowcount."""
        self._ensure_connected()
        cur = self._require_connection().execute(sql, params)
        self._require_connection().commit()
        return cur.rowcount

    # ------------------------------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run statements inside an explicit SQLite transaction."""
        conn = self._require_connection()
        conn.execute("BEGIN")
        try:
            yield conn
        except Exception:
            conn.rollback()
            raise
        else:
            conn.commit()

    # ------------------------------------------------------------------
    def close(self) -> None:
        """Close the connection and surface close failures."""
        if self._closed:
            return

        if self._conn is None:
            self._closed = True
            return

        try:
            self._conn.close()
        except Exception as exc:
            self._closed = True
            raise RuntimeError(
                "Failed to close PHOENIX SQLite database"
            ) from exc
        finally:
            self._closed = True

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------

    def validate_candle(self, row: Dict[str, Any]) -> bool:
        """Validate a candle row for impossible OHLC relationships.

        Checks:
        - high >= max(open, close)
        - low <= min(open, close)
        - high >= low
        - volume >= 0
        - price positivity
        """
        try:
            open_ = row.get("open")
            high_ = row.get("high")
            low_ = row.get("low")
            close_ = row.get("close")
            volume_ = row.get("volume")

            # Quick None check — if any field is missing, reject
            if open_ is None or high_ is None or low_ is None or close_ is None or volume_ is None:
                return False

            if not (high_ >= max(open_, close_)):
                return False
            if not (low_ <= min(open_, close_)):
                return False
            if not (high_ >= low_):
                return False
            if not (volume_ >= 0):
                return False
            if not (open_ > 0 and high_ > 0 and low_ > 0 and close_ > 0):
                return False

            return True
        except (TypeError, ValueError):
            return False

    def validate_timestamp(self, ts: str) -> bool:
        """Validate that a timestamp string is a well-formed ISO-8601 UTC."""
        import re
        pattern = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$"
        return bool(re.match(pattern, ts))
