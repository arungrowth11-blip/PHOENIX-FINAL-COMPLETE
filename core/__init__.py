# core — PHOENIX FINAL foundational primitives
# ---------------------------------------------------------------------------
# OK / STALE / UNKNOWN contract for signal/mode decisions
# Fail-closed outcomes: no decision is ever "implied" or "manufactured"
# UTC and monotonic time utilities with drift detection
# Structured logging correlation IDs
# Validated config with hard clamps
# SQLite + WAL + migration foundation

from .outcomes import Outcome, OK, STALE, UNKNOWN
from .timeutils import utc_now, monotonic_now, drift_check, NextAction
from .logging_setup import setup_logging, get_logger, CorrelationIdFilter
from .config import Settings, validate_settings, SettingsError
from .database import Database

__all__ = [
    "Outcome",
    "OK",
    "STALE",
    "UNKNOWN",
    "utc_now",
    "monotonic_now",
    "drift_check",
    "NextAction",
    "setup_logging",
    "get_logger",
    "CorrelationIdFilter",
    "Settings",
    "validate_settings",
    "SettingsError",
    "Database",
]
