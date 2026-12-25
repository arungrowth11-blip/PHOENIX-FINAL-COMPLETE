"""Explicit multi-timeframe evidence contract with anti-lookahead checks."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal


Bias = Literal[-1, 0, 1]


@dataclass(frozen=True, slots=True)
class TimeframeEvidence:
    timeframe: str
    timestamp: datetime
    bias: Bias
    strength: float
    confirmed: bool

    def __post_init__(self) -> None:
        if self.timeframe not in {"4h", "1h", "15m", "5m"}:
            raise ValueError("unsupported PHOENIX timeframe")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timezone.utc.utcoffset(self.timestamp):
            raise ValueError("timeframe timestamp must be UTC")
        if self.bias not in (-1, 0, 1):
            raise ValueError("bias must be -1, 0 or 1")
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError("strength must be in [0, 1]")


@dataclass(frozen=True, slots=True)
class MultiTimeframeContext:
    four_hour: TimeframeEvidence
    one_hour: TimeframeEvidence
    fifteen_minute: TimeframeEvidence
    five_minute: TimeframeEvidence

    def __post_init__(self) -> None:
        expected = (
            (self.four_hour, "4h"), (self.one_hour, "1h"),
            (self.fifteen_minute, "15m"), (self.five_minute, "5m"),
        )
        for evidence, timeframe in expected:
            if evidence.timeframe != timeframe:
                raise ValueError(f"expected {timeframe} evidence")
            if not evidence.confirmed:
                raise ValueError(f"{timeframe} evidence is not confirmed")
        times = [item.timestamp for item, _ in expected]
        if times != sorted(times):
            raise ValueError("multi-timeframe evidence is out of chronological order")
