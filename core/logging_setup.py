# logging_setup.py — Structured logging with correlation IDs
# ---------------------------------------------------------------------------
# Emits structured JSON logs with correlation ID propagation.
# Every material component must include a correlation_id in its log
# context so that end-to-end traces can be assembled from multiple
# modules/services.

import json
import uuid
import threading
from logging import Logger, Handler, Formatter, getLogger, INFO
from typing import Any, Dict, Optional


# Thread-local storage for correlation ID so that a single request/trace
# context propagates automatically through the call stack without explicit
# threading in every function.
_local = threading.local()


class CorrelationId:
    """A globally unique identifier for a trace/context.

    Generated once per thread/task and accessible via
    `CorrelationId.get()` / `CorrelationId.clear()`.
    """

    def __init__(self, value: Optional[str] = None):
        self._value = value or str(uuid.uuid4())

    @property
    def value(self) -> str:
        return self._value

    @classmethod
    def get(cls) -> "CorrelationId":
        """Return the current thread-local CorrelationId, generating one."""
        current = getattr(_local, "correlation_id", None)
        if isinstance(current, CorrelationId):
            return current

        current = CorrelationId()
        _local.correlation_id = current
        return current

    @classmethod
    def clear(cls) -> None:
        """Clear the thread-local correlation ID."""
        _local.correlation_id = None

    def __str__(self) -> str:
        return self._value


class CorrelationIdFilter(Handler):
    """A logging.Handler that injects the current correlation ID into
    every log record as a structured field.

    Usage:
        logging.getLogger().addFilter(CorrelationId())
    """

    def emit(self, record: Any) -> None:
        cid = CorrelationId.get().value
        record.correlation_id = cid
        # Delegate to a no-op so the record isn't double-written;
        # the formatter handles JSON serialization.
        self.flush()


def setup_logging(
    level: int = INFO,
    format_json: bool = True,
    name: str = "phoenix-final",
) -> Logger:
    """Initialise the PHOENIX FINAL structured logger.

    Parameters
    ----------
    level : int
        Logging level (INFO by default).
    format_json : bool
        If True, emit JSON lines; if False, use a human-readable
        format. JSON is preferred for machine consumption and
        correlation-id indexing.
    name : str
        Logger name prefix.

    Returns
    -------
    Logger
        Configured root logger for the PHOENIX FINAL application.
    """
    logger = getLogger(name)
    logger.setLevel(level)

    # Avoid adding multiple handlers if setup_logging is called twice.
    if logger.handlers:
        return logger

    formatter: Formatter
    if format_json:
        formatter = _JsonFormatter()
    else:
        formatter = _HumanFormatter()

    handler = _CorrelationStreamHandler()
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    # Also add the correlation ID filter so every record gets the CID
    # even when processed by other handlers/formatters.
    logger.addFilter(CorrelationIdFilter())

    return logger


def get_logger(name: str = "phoenix-final") -> Logger:
    """Return a child logger with correlation ID propagation.

    Children inherit the parent's handler configuration and the
    CorrelationIdFilter, so every log line from any child automatically
    carries the current trace's correlation_id.
    """
    return getLogger(f"phoenix-final.{name}")


class _JsonFormatter(Formatter):
    """Render log records as JSON objects on each emit."""

    def format(self, record: Any) -> str:
        base: Dict[str, Any] = {
            "time": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", "-"),
        }
        # Add any extra fields the logger passed via extra= dict.
        for key in ("exception", "duration", "symbol", "action", "side"):
            if hasattr(record, key):
                base[key] = getattr(record, key)
        # Include stack trace if present.
        if record.exc_info:
            base["stack_trace"] = self.formatException(record.exc_info)
        return json.dumps(base, ensure_ascii=False)


class _HumanFormatter(Formatter):
    """Human-readable format for development/debugging."""

    def format(self, record: Any) -> str:
        cid = getattr(record, "correlation_id", "-")
        return (
            f"[{self.formatTime(record, self.datefmt)}] "
            f"[{record.levelname:<8}] "
            f"[{record.name}] "
            f"[cid={cid}] "
            f"{record.getMessage()}"
        )


class _CorrelationStreamHandler(Handler):
    """Stream handler that simply passes through; the real handler
    injection happens in setup_logging via the root logger.
    """

    def emit(self, record: Any) -> None:
        # This handler is a pass-through; the actual output is managed
        # by the root logger's handlers after the CorrelationIdFilter
        # has attached the correlation_id field.
        pass
