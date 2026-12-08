"""Structured logging setup (structlog).

Every log line is a set of key/value pairs instead of a free-text sentence, e.g.
`event="meal_logged" user_id=42 kcal=350 request_id="..."`. That makes logs
searchable on Railway. Values bound with `bind_contextvars` (like `request_id`)
are attached automatically to every log line written during that request.

Named `log.py` (not `logging.py`) so it never shadows Python's own `logging`.
"""

import logging

import structlog

from app.config import Settings


def configure_logging(settings: Settings) -> None:
    """Configure structlog once at startup, based on settings."""
    renderer: structlog.typing.Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,  # adds request_id etc.
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[settings.log_level]
        ),
        # False so loggers created at import time (module-level `log`) pick up
        # the configuration applied later in create_app().
        cache_logger_on_first_use=False,
    )
    # Libraries (uvicorn, apscheduler...) log through Python's standard `logging`.
    # Send those lines through the same renderer, so Railway sees one format.
    level = logging.getLevelNamesMapping()[settings.log_level]
    handler = logging.StreamHandler()
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
            ],
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for uvicorn_logger in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(uvicorn_logger).handlers = []
        logging.getLogger(uvicorn_logger).propagate = True
    # The HTTP client logs every request URL at INFO, and Telegram URLs contain the
    # bot token. Keep those libraries at WARNING so the token never reaches logs.
    # uvicorn's access log would print /charts/<token> paths (a 24 h credential),
    # and apscheduler logs every minute's run: both at WARNING too.
    for noisy_library in ("httpx", "httpcore", "telegram", "uvicorn.access", "apscheduler"):
        logging.getLogger(noisy_library).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    """Return a logger tagged with the module name. Use: `log = get_logger(__name__)`."""
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(module=name)
    return logger
