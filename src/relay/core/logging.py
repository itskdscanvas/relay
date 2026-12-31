import logging
import sys
import traceback
from collections.abc import MutableMapping
from pathlib import Path
from types import TracebackType
from typing import Any

import structlog

type Event = MutableMapping[str, Any]
type ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]

PACKAGE_ROOT = str(Path(__file__).parents[1])
REDACTED = "[redacted]"
SENSITIVE_WORDS = (
    "password",
    "token",
    "secret",
    "cookie",
    "authorization",
    "api_key",
    "ingest_key",
)
SENSITIVE_KEYS = frozenset({"key", "properties", "body"})


def redact(_logger: object, _method: str, event: Event) -> Event:
    """Last line of defence. Call sites should not pass sensitive values at all."""
    for name in event:
        lowered = name.lower()
        if lowered in SENSITIVE_KEYS or any(word in lowered for word in SENSITIVE_WORDS):
            event[name] = REDACTED
    return event


def _summarise(trace: TracebackType | None) -> list[str]:
    """Our own frames plus the one that raised. Library internals only add noise."""
    frames = traceback.extract_tb(trace)
    return [
        f"{frame.filename}:{frame.lineno} {frame.name}"
        for frame in frames
        if frame.filename.startswith(PACKAGE_ROOT) or frame is frames[-1]
    ]


class DescribeException:
    """Log where an exception happened without its message.

    Messages from the database driver and from validators can quote user input, so they are
    only included when explicitly allowed (local development).
    """

    def __init__(self, *, include_message: bool) -> None:
        self._include_message = include_message

    def __call__(self, _logger: object, _method: str, event: Event) -> Event:
        info = self._resolve(event.pop("exc_info", None))
        if info is None:
            return event
        kind, error, trace = info
        event["exception"] = f"{kind.__module__}.{kind.__qualname__}"
        event["trace"] = _summarise(trace)
        if self._include_message:
            event["exception_message"] = str(error)
        return event

    @staticmethod
    def _resolve(value: object) -> ExcInfo | None:
        if isinstance(value, BaseException):
            return type(value), value, value.__traceback__
        if isinstance(value, tuple) and len(value) == 3 and isinstance(value[1], BaseException):
            return type(value[1]), value[1], value[2]
        if value:
            kind, error, trace = sys.exc_info()
            if kind is not None and error is not None:
                return kind, error, trace
        return None


def configure_logging(level: str, *, include_exception_messages: bool) -> None:
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        DescribeException(include_message=include_exception_messages),
        redact,
    ]
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[structlog.stdlib.PositionalArgumentsFormatter(), *shared],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # At debug level SQLAlchemy logs the rows it reads, which hold event properties and hashes.
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    # Uvicorn's access log prints raw URLs. The request middleware logs route templates instead.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("uvicorn.access").propagate = False
