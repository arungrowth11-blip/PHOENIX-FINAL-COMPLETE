from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class _CircuitState:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0


class ExchangeCircuitBreakers:
    """Per-process exchange breaker; counts final scan failures, not retries.

    Three final failures open a five-minute cooldown. A successful complete
    scan resets only that exchange. The injected clock makes tests deterministic.
    """

    def __init__(self, *, threshold: int = 3, cooldown_seconds: float = 300.0):
        if threshold < 1 or cooldown_seconds <= 0:
            raise ValueError("threshold and cooldown_seconds must be positive")
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._states: dict[str, _CircuitState] = {}

    def can_attempt(self, exchange: str, now: float) -> tuple[bool, float]:
        state = self._states.setdefault(exchange.upper(), _CircuitState())
        remaining = max(0.0, state.cooldown_until - now)
        if remaining <= 0 and state.cooldown_until:
            state.cooldown_until = 0.0
            state.consecutive_failures = 0
        return remaining <= 0, remaining

    def record_failure(self, exchange: str, now: float) -> None:
        state = self._states.setdefault(exchange.upper(), _CircuitState())
        state.consecutive_failures += 1
        if state.consecutive_failures >= self.threshold:
            state.cooldown_until = now + self.cooldown_seconds

    def record_success(self, exchange: str) -> None:
        self._states[exchange.upper()] = _CircuitState()

    def snapshot(self) -> dict[str, dict[str, float | int]]:
        return {key: {"consecutive_failures": value.consecutive_failures,
                      "cooldown_until": value.cooldown_until}
                for key, value in self._states.items()}
