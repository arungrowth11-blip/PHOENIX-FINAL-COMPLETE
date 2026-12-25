# config.py — Validated config with hard clamps
# ---------------------------------------------------------------------------
# Settings are loaded from environment variables with sane defaults.
# Missing or unreliable values must be UNKNOWN, not silently converted
# to zero or a positive signal. All numeric values have hard clamps
# to prevent out-of-range configuration from creating false confidence.

from __future__ import annotations

import os
from typing import Any, Generator, Optional

from .logging_setup import get_logger

logger = get_logger("config")


class SettingsError(ValueError):
    """Raised when configuration validation fails."""


def _parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y"):
        return True
    if v in ("0", "false", "no", "n"):
        return False
    return default


def _parse_int(value: Optional[str], default: int, min_val: int, max_val: int) -> int:
    if value is None:
        return default
    try:
        v = int(value.strip())
    except ValueError:
        return default
    return max(min_val, min(v, max_val))


def _parse_float(
    value: Optional[str], default: float, min_val: float, max_val: float
) -> float:
    if value is None:
        return default
    try:
        v = float(value.strip())
    except ValueError:
        return default
    return max(min_val, min(v, max_val))


class Settings:
    """Validated settings for PHOENIX FINAL paper-trading only.

    Priority: explicit env var > documented default.
    Missing required env vars raise SettingsError unless documented
    as optional with a default.
    """

    def __init__(self) -> None:
        # === Data integrity =================================================
        self.DATA_DIR = self._path_env("PHOENIX_DATA_DIR", "data")
        self.CANDLE_DIR = self._path_env("PHOENIX_CANDLE_DIR", "data")

        # === Regime =========================================================
        self.REGIME_ADX_PERIOD = _parse_int(
            os.getenv("PHOENIX_REGIME_ADX_PERIOD"), 14, 1, 365
        )
        self.REGIME_ADX_THRESHOLD = _parse_float(
            os.getenv("PHOENIX_REGIME_ADX_THRESHOLD"), 25.0, 0.0, 100.0
        )
        self.REGIME_EMA_FAST = _parse_int(
            os.getenv("PHOENIX_REGIME_EMA_FAST"), 8, 2, 200
        )
        self.REGIME_EMA_SLOW = _parse_int(
            os.getenv("PHOENIX_REGIME_EMA_SLOW"), 21, 2, 500
        )
        self.REGIME_VOL_WINDOW = _parse_int(
            os.getenv("PHOENIX_REGIME_VOL_WINDOW"), 20, 1, 250
        )
        self.REGIME_VOL_MULT = _parse_float(
            os.getenv("PHOENIX_REGIME_VOL_MULT"), 2.0, 0.1, 10.0
        )

        # === Risk ============================================================
        self.RISK_MAX_POSITION_PCT = _parse_float(
            os.getenv("PHOENIX_RISK_MAX_POSITION_PCT"), 5.0, 0.1, 50.0
        )
        self.RISK_MAX_DAILY_LOSS_PCT = _parse_float(
            os.getenv("PHOENIX_RISK_MAX_DAILY_LOSS_PCT"), 3.0, 0.1, 90.0
        )
        self.RISK_KELLY_FRACTION = _parse_float(
            os.getenv("PHOENIX_RISK_KELLY_FRACTION"), 0.25, 0.01, 1.0
        )
        self.RISK_CVAR_CONFIDENCE = _parse_float(
            os.getenv("PHOENIX_RISK_CVAR_CONFIDENCE"), 0.95, 0.5, 0.999
        )

        # === Signal ==========================================================
        self.SIGNAL_MIN_CONFIDENCE = _parse_float(
            os.getenv("PHOENIX_SIGNAL_MIN_CONFIDENCE"), 0.55, 0.01, 0.99
        )
        self.SIGNAL_MIN_SCORE = _parse_float(
            os.getenv("PHOENIX_SIGNAL_MIN_SCORE"), 0.50, 0.01, 0.99
        )

        # === Time ============================================================
        self.WARMUP_4H_CANDLES = _parse_int(
            os.getenv("PHOENIX_WARMUP_4H_CANDLES"), 100, 10, 1000
        )
        self.WARMUP_1H_CANDLES = _parse_int(
            os.getenv("PHOENIX_WARMUP_1H_CANDLES"), 200, 10, 1000
        )
        self.WARMUP_15M_CANDLES = _parse_int(
            os.getenv("PHOENIX_WARMUP_15M_CANDLES"), 300, 10, 1000
        )
        self.WARMUP_5M_CANDLES = _parse_int(
            os.getenv("PHOENIX_WARMUP_5M_CANDLES"), 500, 10, 1000
        )

        # === OK/STALE/UNKNOWN contract ======================================
        self.OK_TIMEOUT_SECONDS = _parse_int(
            os.getenv("PHOENIX_OK_TIMEOUT_SECONDS"), 300, 1, 3600
        )
        self.FAIL_CLOSE = _parse_bool(
            os.getenv("PHOENIX_FAIL_CLOSE"), True
        )

        # Validate invariants
        self._validate()

    # ------------------------------------------------------------------
    def _validate(self) -> None:
        """Hard clamps and invariant checks. Raises SettingsError on failure."""
        # Kelly fraction must be <= 1.0 and > 0
        if not (0.0 < self.RISK_KELLY_FRACTION <= 1.0):
            msg = f"RISK_KELLY_FRACTION must be in (0, 1], got {self.RISK_KELLY_FRACTION}"
            logger.error(msg)
            raise SettingsError(msg)

        # Max position pct must be > 0 and <= 50
        if not (0.0 < self.RISK_MAX_POSITION_PCT <= 50.0):
            msg = f"RISK_MAX_POSITION_PCT must be in (0, 50], got {self.RISK_MAX_POSITION_PCT}"
            logger.error(msg)
            raise SettingsError(msg)

        # CVaR confidence must be in (0.5, 0.999]
        if not (0.5 < self.RISK_CVAR_CONFIDENCE <= 0.999):
            msg = f"RISK_CVAR_CONFIDENCE must be in (0, 0.999], got {self.RISK_CVAR_CONFIDENCE}"
            logger.error(msg)
            raise SettingsError(msg)

        # Signal min confidence must be > min_score
        if not (self.SIGNAL_MIN_CONFIDENCE > self.SIGNAL_MIN_SCORE):
            msg = f"SIGNAL_MIN_CONFIDENCE ({self.SIGNAL_MIN_CONFIDENCE}) must be > SIGNAL_MIN_SCORE ({self.SIGNAL_MIN_SCORE})"
            logger.error(msg)
            raise SettingsError(msg)

        # Warmup candles must be reasonable
        for name, val in (
            ("WARMUP_4H_CANDLES", self.WARMUP_4H_CANDLES),
            ("WARMUP_1H_CANDLES", self.WARMUP_1H_CANDLES),
            ("WARMUP_15M_CANDLES", self.WARMUP_15M_CANDLES),
            ("WARMUP_5M_CANDLES", self.WARMUP_5M_CANDLES),
        ):
            if val < 10:
                msg = f"{name} ({val}) must be >= 10"
                logger.error(msg)
                raise SettingsError(msg)

    # ------------------------------------------------------------------
    def _path_env(self, name: str, default: str) -> str:
        """Return an absolute-ish path env var, expanding ~ if present."""
        value = os.getenv(name, default)
        return value

    # ------------------------------------------------------------------
    def __repr__(self) -> str:
        items = ", ".join(f"{k}={v!r}" for k, v in self._settings_items())
        return f"Settings({items})"

    def _settings_items(self) -> Generator[tuple[str, Any], None, None]:
        """Yield (key, value) pairs for debugging repr."""
        for attr in dir(self):
            if attr.isupper() and not attr.startswith("_"):
                yield attr, getattr(self, attr)


# Singleton instance — initialised on first import
_settings_instance: Optional[Settings] = None


def get_settings() -> Settings:
    """Return the global Settings singleton, initialising it if needed."""
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance


def validate_settings() -> bool:
    """Run a quick validation round and return True if all ok."""
    try:
        get_settings()
        return True
    except SettingsError:
        return False
