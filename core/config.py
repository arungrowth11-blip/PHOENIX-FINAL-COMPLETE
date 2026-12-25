"""Validated PHOENIX configuration with a strict paper-only invariant."""
from __future__ import annotations

import math
import os
from typing import Any, Generator, Optional

from .logging_setup import get_logger

logger = get_logger("config")


class SettingsError(ValueError):
    """Raised when configuration is malformed or violates safety invariants."""


def _parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    normalised = value.strip().lower()
    if normalised in ("1", "true", "yes", "y"):
        return True
    if normalised in ("0", "false", "no", "n"):
        return False
    raise SettingsError(f"invalid boolean environment value: {normalised!r}")


def _parse_int(value: Optional[str], default: int, min_val: int, max_val: int) -> int:
    if value is None:
        return default
    try:
        parsed = int(value.strip())
    except (ValueError, AttributeError) as exc:
        raise SettingsError("invalid integer environment value") from exc
    return max(min_val, min(parsed, max_val))


def _parse_float(value: Optional[str], default: float, min_val: float, max_val: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value.strip())
    except (ValueError, AttributeError) as exc:
        raise SettingsError("invalid numeric environment value") from exc
    if not math.isfinite(parsed):
        raise SettingsError("numeric environment values must be finite")
    return max(min_val, min(parsed, max_val))


class Settings:
    """Validated settings. Live trading is explicitly unsupported."""

    def __init__(self) -> None:
        self.DATA_DIR = self._path_env("PHOENIX_DATA_DIR", "data")
        self.CANDLE_DIR = self._path_env("PHOENIX_CANDLE_DIR", "data")
        self.PAPER_TRADING_ENABLED = _parse_bool(os.getenv("PHOENIX_PAPER_TRADING_ENABLED"), True)
        self.LIVE_TRADING_ENABLED = _parse_bool(os.getenv("PHOENIX_LIVE_TRADING_ENABLED"), False)

        self.REGIME_ADX_PERIOD = _parse_int(os.getenv("PHOENIX_REGIME_ADX_PERIOD"), 14, 1, 365)
        self.REGIME_ADX_THRESHOLD = _parse_float(os.getenv("PHOENIX_REGIME_ADX_THRESHOLD"), 25.0, 0.0, 100.0)
        self.REGIME_EMA_FAST = _parse_int(os.getenv("PHOENIX_REGIME_EMA_FAST"), 8, 2, 200)
        self.REGIME_EMA_SLOW = _parse_int(os.getenv("PHOENIX_REGIME_EMA_SLOW"), 21, 2, 500)
        self.REGIME_VOL_WINDOW = _parse_int(os.getenv("PHOENIX_REGIME_VOL_WINDOW"), 20, 1, 250)
        self.REGIME_VOL_MULT = _parse_float(os.getenv("PHOENIX_REGIME_VOL_MULT"), 2.0, 0.1, 10.0)

        self.RISK_MAX_POSITION_PCT = _parse_float(os.getenv("PHOENIX_RISK_MAX_POSITION_PCT"), 5.0, 0.1, 50.0)
        self.RISK_MAX_DAILY_LOSS_PCT = _parse_float(os.getenv("PHOENIX_RISK_MAX_DAILY_LOSS_PCT"), 3.0, 0.1, 90.0)
        self.RISK_KELLY_FRACTION = _parse_float(os.getenv("PHOENIX_RISK_KELLY_FRACTION"), 0.25, 0.01, 1.0)
        self.RISK_CVAR_CONFIDENCE = _parse_float(os.getenv("PHOENIX_RISK_CVAR_CONFIDENCE"), 0.95, 0.500001, 0.999)

        self.SIGNAL_MIN_CONFIDENCE = _parse_float(os.getenv("PHOENIX_SIGNAL_MIN_CONFIDENCE"), 0.65, 0.01, 0.99)
        self.SIGNAL_MIN_SCORE = _parse_float(os.getenv("PHOENIX_SIGNAL_MIN_SCORE"), 0.50, 0.01, 0.99)

        self.WARMUP_4H_CANDLES = _parse_int(os.getenv("PHOENIX_WARMUP_4H_CANDLES"), 100, 10, 1000)
        self.WARMUP_1H_CANDLES = _parse_int(os.getenv("PHOENIX_WARMUP_1H_CANDLES"), 200, 10, 1000)
        self.WARMUP_15M_CANDLES = _parse_int(os.getenv("PHOENIX_WARMUP_15M_CANDLES"), 300, 10, 1000)
        self.WARMUP_5M_CANDLES = _parse_int(os.getenv("PHOENIX_WARMUP_5M_CANDLES"), 500, 10, 1000)
        self.OK_TIMEOUT_SECONDS = _parse_int(os.getenv("PHOENIX_OK_TIMEOUT_SECONDS"), 300, 1, 3600)
        self.FAIL_CLOSE = _parse_bool(os.getenv("PHOENIX_FAIL_CLOSE"), True)
        self._validate()

    def _validate(self) -> None:
        if self.LIVE_TRADING_ENABLED:
            raise SettingsError("live trading is disabled in this PHOENIX release")
        if not self.PAPER_TRADING_ENABLED:
            raise SettingsError("paper trading must remain enabled")
        if self.REGIME_EMA_FAST >= self.REGIME_EMA_SLOW:
            raise SettingsError("REGIME_EMA_FAST must be less than REGIME_EMA_SLOW")
        if not 0 < self.RISK_KELLY_FRACTION <= 1:
            raise SettingsError("RISK_KELLY_FRACTION must be in (0, 1]")
        if not 0 < self.RISK_MAX_POSITION_PCT <= 50:
            raise SettingsError("RISK_MAX_POSITION_PCT must be in (0, 50]")
        if not 0 < self.RISK_MAX_DAILY_LOSS_PCT <= 90:
            raise SettingsError("RISK_MAX_DAILY_LOSS_PCT must be in (0, 90]")
        if not 0.5 < self.RISK_CVAR_CONFIDENCE < 1:
            raise SettingsError("RISK_CVAR_CONFIDENCE must be in (0.5, 1)")
        if self.SIGNAL_MIN_CONFIDENCE <= self.SIGNAL_MIN_SCORE:
            raise SettingsError("SIGNAL_MIN_CONFIDENCE must be greater than SIGNAL_MIN_SCORE")

    @staticmethod
    def _path_env(name: str, default: str) -> str:
        return os.path.expanduser(os.getenv(name, default))

    def __repr__(self) -> str:
        return f"Settings(paper_only={self.PAPER_TRADING_ENABLED and not self.LIVE_TRADING_ENABLED})"

    def _settings_items(self) -> Generator[tuple[str, Any], None, None]:
        for attr in dir(self):
            if attr.isupper() and not attr.startswith("_"):
                yield attr, getattr(self, attr)


_settings_instance: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance


def validate_settings() -> bool:
    try:
        get_settings()
        return True
    except SettingsError:
        return False
