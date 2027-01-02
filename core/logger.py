import logging
import re
import sys

import structlog
from structlog.typing import EventDict, WrappedLogger

PRIVATE_WORDS = frozenset(
    {
        "answer",
        "authorization",
        "facts",
        "key",
        "password",
        "question",
        "secret",
        "text",
        "token",
        "uri",
    }
)
SECRET_VALUE = re.compile(r"mongodb(?:\+srv)?://\S+|bearer\s+\S+", re.IGNORECASE)


def _is_private(name: str) -> bool:
    """Tell whether a log field name holds private data."""
    return not PRIVATE_WORDS.isdisjoint(name.lower().replace("-", "_").split("_"))


def _clean(value: object) -> object:
    """Remove private fields and secret values at any depth."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if not _is_private(str(k))}
    if isinstance(value, list | tuple):
        return [_clean(item) for item in value]
    if isinstance(value, str):
        return SECRET_VALUE.sub("[removed]", value)
    return value


def drop_private(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Structlog processor that keeps user text and secrets out of every line."""
    return {k: _clean(v) for k, v in event_dict.items() if not _is_private(k)}


def configure_logging(level: str) -> None:
    """Set up JSON logs for the whole process.

    Args:
        level: A standard level name such as INFO.
    """
    number = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            drop_private,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(number),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


def bind_request_id(request_id: str) -> None:
    """Add the request ID to every log line of the current request."""
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
