"""Structured logging with correctly applied correlation-ID filters."""
from __future__ import annotations

import json
import sys
import threading
import uuid
from logging import Filter, Handler, Logger, Formatter, StreamHandler, getLogger, INFO
from typing import Any

_local = threading.local()


class CorrelationId:
    """Thread-local correlation ID for one synchronous execution context."""
    def __init__(self, value: str | None = None) -> None:
        self._value = value or str(uuid.uuid4())

    @property
    def value(self) -> str:
        return self._value

    @classmethod
    def get(cls) -> "CorrelationId":
        current = getattr(_local, "correlation_id", None)
        if not isinstance(current, CorrelationId):
            current = cls()
            _local.correlation_id = current
        return current

    @classmethod
    def clear(cls) -> None:
        _local.correlation_id = None

    def __str__(self) -> str:
        return self._value


class CorrelationIdFilter(Filter):
    """Inject correlation_id using the logging.Filter contract."""
    def filter(self, record: Any) -> bool:
        record.correlation_id = CorrelationId.get().value
        return True


class _JsonFormatter(Formatter):
    def format(self, record: Any) -> str:
        payload: dict[str, Any] = {
            "time": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", "-"),
        }
        for key in ("duration", "symbol", "action", "side", "event"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["stack_trace"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, allow_nan=False)


class _HumanFormatter(Formatter):
    def format(self, record: Any) -> str:
        return (
            f"[{self.formatTime(record, self.datefmt)}] "
            f"[{record.levelname:<8}] [{record.name}] "
            f"[cid={getattr(record, 'correlation_id', '-')}] "
            f"{record.getMessage()}"
        )


def _normalise_name(name: str) -> str:
    if not name:
        raise ValueError("logger name must be non-empty")
    if name == "phoenix-final" or name.startswith("phoenix-final."):
        return name
    return f"phoenix-final.{name}"


def setup_logging(level: int = INFO, format_json: bool = True, name: str = "phoenix-final") -> Logger:
    """Configure one real stderr stream handler; repeated calls are idempotent."""
    logger = getLogger(_normalise_name(name))
    logger.setLevel(level)
    logger.propagate = False
    if logger.handlers:
        return logger
    handler: Handler = StreamHandler(sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(_JsonFormatter() if format_json else _HumanFormatter())
    handler.addFilter(CorrelationIdFilter())
    logger.addHandler(handler)
    return logger


def get_logger(name: str = "phoenix-final") -> Logger:
    """Return a PHOENIX-namespaced logger."""
    return getLogger(_normalise_name(name))
